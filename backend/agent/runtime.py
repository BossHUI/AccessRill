"""One in-memory diagnostic task. Control methods run on the owning asyncio loop."""

import asyncio
import sqlite3
from datetime import UTC, datetime
from time import monotonic
from uuid import uuid4

from ..mcp_server.server import TOOLS
from . import executor
from .context import project
from .evidence import Evidence, whole_window
from .guardrails import Budget, Meter, Stop, Usage
from .providers import SYSTEM, Action, Temporary, Unavailable, encode


class Task:
    def __init__(self, reader, scope, model=None, *, budget=Budget(), authorize=None):
        if reader.source_id != scope.source_id:
            raise PermissionError
        self.id = uuid4().hex
        self.reader, self.scope, self.model = reader, scope, model
        self.focus = scope.focus
        self.authorize = authorize
        self.budget = budget
        self.meter = Meter(budget, model.pricing if model else None)
        self.evidence = Evidence(scope, reader.dataset)
        self.trace = []
        self.state = "created"
        self.reason = None
        self.verified = []
        self.pending = []
        self._seen = set()
        self._gate = asyncio.Event()
        self._gate.set()
        self._active = None
        self._started = None
        self._finished = None
        self._cancel = False

    def pause(self):
        if self.state != "running":
            raise ValueError("只能暂停运行中的任务")
        self.state = "paused"
        self._gate.clear()

    def resume(self):
        if self.state != "paused":
            raise ValueError("只能恢复暂停中的任务")
        self.state = "running"
        self._gate.set()

    def cancel(self):
        if self.state not in ("created", "running", "paused"):
            return
        self._cancel = True
        self._gate.set()
        if self._active:
            self._active.cancel()
        if self.state == "created":
            self.state = self.reason = "cancelled"
        else:
            self.state = "cancelling"

    def remaining(self):
        if self._cancel:
            raise Stop("cancelled")
        left = self.budget.seconds - (monotonic() - self._started)
        if left <= 0:
            raise Stop("time_budget")
        return left

    async def checkpoint(self):
        while True:
            await self._check_scope()
            if self._gate.is_set():
                return

    async def _check_scope(self):
        try:
            async with asyncio.timeout(self.remaining()):
                while not self._gate.is_set():
                    await self._gate.wait()
        except TimeoutError:
            raise Stop("time_budget") from None
        self.remaining()
        if (
            self.reader.source_id != self.scope.source_id
            or self.reader.dataset != self.evidence.dataset
            or self.authorize is not None
            and not self.authorize(self.scope)
        ):
            raise Stop("access_denied")
        await asyncio.to_thread(self.reader.check_access)
        self.remaining()

    async def invoke(self, kind, operation, *, reserve=None, tool=None, args=None):
        m = self.meter
        for retry in range(self.budget.retries + 1):
            if retry:
                await asyncio.sleep(min(0.05 * 2 ** (retry - 1), self.remaining()))
            await self.checkpoint()
            m.check(reserve)
            timeout = min(self.budget.timeout, self.remaining())
            event = dict(
                kind=kind, retry=retry, at=datetime.now(UTC).isoformat(), error=None
            )
            self.trace.append(event)
            if kind == "tool":
                m.tools += 1
                event.update(tool=tool, arguments={**self.scope.window(), **args})
                if tool in executor.PAGED:
                    event["arguments"]["limit"] = 5
            else:
                m.rounds += 1
            begin = monotonic()
            usage = reserve
            try:
                self._active = asyncio.create_task(operation())
                async with asyncio.timeout(timeout):
                    result = await self._active
                if kind == "model":
                    usage = result.usage or reserve
                return result, event
            except asyncio.CancelledError:
                event["error"] = "cancelled"
                raise
            except (
                TimeoutError,
                Temporary,
                BlockingIOError,
                sqlite3.OperationalError,
            ) as exc:
                if isinstance(exc, sqlite3.OperationalError) and getattr(
                    exc, "sqlite_errorcode", None
                ) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                    event["error"] = "query_failed"
                    raise Stop("query_failed") from None
                event["error"] = (
                    "timeout" if isinstance(exc, TimeoutError) else "temporary"
                )
            except PermissionError:
                event["error"] = "access_denied"
                raise
            except (Unavailable, ValueError, TypeError, OverflowError):
                event["error"] = (
                    "model_unavailable" if kind == "model" else "query_failed"
                )
                raise Stop(event["error"]) from None
            finally:
                self._active = None
                event["elapsed_ms"] = round((monotonic() - begin) * 1000, 2)
                event["usage"] = usage.model_dump() if usage else None
                event["cost_microusd"] = m.cost(usage) if usage else 0
                if usage:
                    try:
                        m.charge(usage)
                    except Stop as exc:
                        event["error"] = str(exc)
                        raise
            self.remaining()
        raise Stop(event["error"])

    async def query(self, name, args):
        obs, _ = await self._query(name, args)
        return obs

    async def _query(self, name, args, *, local=False):
        params, key = executor.bind(self.reader, self.evidence, name, args, local=local)
        if (name, key) in self._seen:
            raise Stop("repeated_query")
        self._seen.add((name, key))
        data, event = await self.invoke(
            "tool",
            lambda: executor.execute(self.reader, name, params),
            tool=name,
            args=args,
        )
        try:
            obs = self.evidence.record(name, args, data)
        except Stop as exc:
            event["error"] = str(exc)
            raise
        event["summary"] = obs
        self.remaining()
        return obs, data

    async def next_action(self):
        context = project(self.evidence)
        context["focus"] = self.focus
        # Conservative UTF-8 byte estimate plus framing. Missing usage or failed
        # attempts consume their entire reservation, including the output ceiling.
        reserve = Usage(
            input_tokens=len((SYSTEM + encode(context)).encode()) + 256,
            output_tokens=self.budget.output_tokens,
            estimated=True,
        )
        reply, event = await self.invoke(
            "model",
            lambda: self.model.complete(context, self.budget.output_tokens),
            reserve=reserve,
        )
        self.remaining()
        try:
            action = Action.model_validate_json(reply.content)
            if action.tool not in TOOLS and action.tool != "finish":
                raise ValueError
            if (action.tool == "finish" and action.arguments) or (
                action.tool != "finish" and action.claims
            ):
                raise ValueError
            self.evidence.pin(action)
        except ValueError:
            event["error"] = "invalid_action"
            raise Stop("invalid_action") from None
        event["action"] = action.tool
        event["support"] = action.support
        event["counter"] = action.counter
        return action

    async def diagnose(self):
        await self.query("detect_anomalies", {})
        if self.model is None:
            raise Stop("rules_only")
        await self.model_loop()

    async def model_loop(self):
        while True:
            action = await self.next_action()
            if action.tool == "finish":
                self.verified, self.pending = self.evidence.verify(action.claims)
                if self.pending:
                    raise Stop("unverified_claim")
                if not self.verified:
                    raise Stop("insufficient_evidence")
                return
            obs = await self.query(action.tool, action.arguments)
            if obs.get("reason") in ("no_results", "evidence_unavailable"):
                raise Stop(obs["reason"])

    async def run(self):
        if self.state == "cancelled":
            return self.report()
        if self.state != "created":
            raise ValueError("每个任务仅可启动一次")
        self._started = monotonic()
        self.state = "running"
        try:
            await self.diagnose()
            self.state = "completed"
        except Stop as exc:
            self.reason = str(exc)
        except PermissionError:
            self.reason = "access_denied"
        except asyncio.CancelledError:
            self.reason = "cancelled"
            if not self._cancel:
                self.state = "cancelled"
                raise
        except Exception:
            self.reason = "internal_error"
        if self.reason:
            self.state = (
                "cancelled"
                if self._cancel
                else "failed"
                if self.reason in ("access_denied", "internal_error", "scope_mismatch")
                else "limited"
            )
            if self._cancel:
                self.reason = "cancelled"
            if (
                self.trace
                and not self.trace[-1].get("error")
                and self.reason
                in (
                    "invalid_arguments",
                    "unknown_reference",
                    "repeated_query",
                    "unverified_claim",
                    "internal_error",
                )
            ):
                self.trace[-1]["error"] = self.reason
        self._finished = monotonic()
        return self.report()

    def report(self):
        meter = self.meter
        missing = [self.reason] if self.reason else []
        for obs in self.evidence.observations:
            for field in ("reason", "baseline_reason", "current_reason"):
                if obs.get(field):
                    missing.append(obs[field])
            if obs.get("baseline_ready") is False:
                missing.append("insufficient_rule_baseline")
            if obs["truncated"]:
                missing.append("partial_results")
        required = {
            "overview": ("total_requests", "server_errors"),
            "traffic": ("total_requests", "avg_qps"),
            "errors": ("total_requests", "server_errors", "rate_5xx"),
            "latency": ("p95", "coverage", "valid_count"),
        }[self.focus or "overview"]
        observed = {
            f["metric"]
            for f in self.evidence.facts.values()
            if f["window"] == "current" and whole_window(f)
        }
        if "qps" in observed:
            observed.add("avg_qps")
        missing.extend("missing_" + k for k in required if k not in observed)
        return dict(
            task_id=self.id,
            elapsed_ms=round(
                ((self._finished or monotonic()) - self._started) * 1000, 2
            )
            if self._started
            else 0,
            state=self.state,
            reason=self.reason,
            scope=self.scope.model_dump(mode="json"),
            dataset=self.reader.dataset,
            model=self.model.name if self.model else None,
            mode=self.model.mode if self.model else "rules",
            pricing=meter.pricing.model_dump(mode="json") if meter.pricing else None,
            budget=self.budget.model_dump(),
            usage=dict(
                rounds=meter.rounds,
                tools=meter.tools,
                tokens=meter.tokens,
                cost_microusd=meter.cost_microusd,
                estimated=meter.estimated,
            ),
            verified=self.verified,
            pending=self.pending,
            confirmed_root_cause=None,
            missing=list(dict.fromkeys(missing)),
            pinned=self.evidence.pinned,
            references=self.evidence.aliases,
            trace=self.trace,
        )
