"""Local skill plans. User text selects an intent, never tool arguments."""

import asyncio
import re
from collections import Counter
from datetime import datetime
from itertools import pairwise

from ..config import ANOMALY_THRESHOLD
from ..services.stats import pct
from .guardrails import Stop
from .report import sample
from .runtime import Task

SKILLS = {
    "errors": "diagnose-5xx",
    "latency": "diagnose-slow-request",
    "traffic": "analyze-traffic-spike",
}
ALERTS = {
    "endpoint": "errors",
    "server": "errors",
    "slow": "latency",
    "frequency": "traffic",
}
INTENTS = {
    "errors": r"5xx|(?<!\d)5\d\d(?!\d)|报错|服务端错误|服务器错误",
    "latency": r"慢|耗时|延迟|p95|latency|slow",
    "traffic": r"流量|访问量|请求量|qps|traffic",
}


def route(question):
    matches = [
        k for k, pattern in INTENTS.items() if re.search(pattern, question, re.I)
    ]
    if len(matches) != 1:
        raise ValueError("请单独询问 5xx、慢请求或流量突增，或直接选择一种技能")
    return matches[0]


def assess(window, label):
    gaps = []
    if window["total_requests"] < 20:
        gaps.append(label + "_sparse")
    if window["minutes_without_requests"]:
        gaps.append(label + "_minute_gaps")
    if not window["total_requests"]:
        gaps.append(label + "_empty")
    return gaps


def hypothesis(name, support, counter, missing, query):
    return dict(
        candidate=name,
        support=support,
        counter=counter,
        missing=missing,
        next_query=query,
    )


class SkillTask(Task):
    def __init__(
        self,
        reader,
        scope,
        *,
        question=None,
        alert_id=None,
        skill=None,
        memory=None,
        model=None,
        **options,
    ):
        if sum(x is not None for x in (question, alert_id, skill)) != 1:
            raise ValueError("请选择一种技能入口")
        if alert_id is not None and (
            type(alert_id) is not int or not 0 < alert_id < 2**63
        ):
            raise ValueError("告警编号无效")
        self.memory = memory
        self._archived = False
        if memory is not None:
            if reader is not memory.reader or scope.actor != memory.actor:
                raise PermissionError
            if options.get("authorize") not in (None, memory.authorize):
                raise ValueError("请在 Memory 上统一配置权限检查")
            options["authorize"] = memory.authorize
        super().__init__(reader, scope, model, **options)
        self.focus = (
            route(question)
            if question is not None
            else next((k for k, v in SKILLS.items() if v == skill), None)
        )
        if self.focus is None and alert_id is None:
            raise ValueError("未知技能")
        self.alert_id = alert_id
        self.observed = {}
        self.location = None
        self.hypotheses = []
        self.gaps = []
        self.outcome = "inconclusive"

    async def run(self):
        result = await super().run()
        if self.memory is None or self._archived:
            return result
        try:
            if self.reason == "access_denied":
                raise PermissionError
            result = await asyncio.to_thread(self.memory._save, self, result)
            self._archived = True
            return result
        except PermissionError:
            self.state, self.reason = "failed", "access_denied"
            return dict(task_id=self.id, state=self.state, reason=self.reason)
        finally:
            self.evidence = None
            self._seen.clear()
            self.trace = []
            self.observed = {}
            self.hypotheses = []
            self.location = None

    async def read(self, tool, **args):
        obs, data = await self._query(tool, args, local=True)
        self.trace[-1]["ref"] = ref = f"Q{len(self.trace)}"
        return ref, data, obs

    async def diagnose(self):
        if self.alert_id is not None:
            ref, result, _ = await self.read("get_alerts", alert_id=self.alert_id)
            if not result["items"]:
                raise Stop("alert_unavailable")
            alert = result["items"][0]
            self.focus = ALERTS.get(alert["type"])
            if not self.focus:
                raise Stop("unsupported_alert")
            alerts = [alert]
        else:
            kind = next(k for k, v in ALERTS.items() if v == self.focus)
            ref, result, _ = await self.read("get_alerts", type=kind)
            alerts = result["items"]
        self.observed["alerts"] = dict(
            ref=ref,
            items=[
                {k: a.get(k) for k in ("id", "time", "type", "path", "status", "ip")}
                for a in alerts
            ],
            truncated=result["truncated"],
        )
        ref, comparison, _ = await self.read(
            "compare_time_windows", traffic=self.focus == "traffic"
        )
        now, base = comparison["current"], comparison["baseline"]
        self.gaps = assess(now, "current") + assess(base, "baseline")
        ready = not self.gaps
        latency_ready = ready and all(
            (w["coverage"] or 0) >= 0.9 and w["p95"] is not None for w in (now, base)
        )
        delta = comparison["delta"] if ready else None
        if delta and not latency_ready:
            delta["p95"] = None
        self.observed["comparison"] = dict(
            ref=ref,
            current=now,
            baseline=base,
            comparable=ready,
            latency_comparable=latency_ready,
            delta=delta,
        )
        if not now["total_requests"]:
            raise Stop("no_results")
        ref, trend, _ = await self.read("get_error_trend")
        if (
            trend["total"] != now["total_requests"]
            or sum(r["server_errors"] for r in trend["trend"]) != now["server_errors"]
        ):
            raise Stop("data_changed")
        codes = Counter()
        for point in trend["trend"]:
            codes.update(point["status_codes"])
        peak = max(trend["trend"], key=lambda r: r["server_errors"])
        self.observed["http"] = dict(
            ref=ref,
            status_codes=dict(codes),
            peak_errors=peak if now["server_errors"] else None,
        )
        if self.focus == "traffic":
            self.traffic(comparison, ready)
            if self.memory and self.location and self.location.get("path"):
                await self.traffic_examples()
        else:
            await self.requests(now, base)
        self.remaining()
        if self.model is not None:
            await self.model_loop()

    async def requests(self, now, base):
        slow = self.focus == "latency"
        incident = "slow" if slow else "5xx"
        if slow:
            if not now["valid_count"]:
                raise Stop("no_latency")
            for label, row in (("current", now), ("baseline", base)):
                if (row["coverage"] or 0) < 0.9 or row["p95"] is None:
                    self.gaps.append(label + "_latency_incomplete")
        elif not now["server_errors"]:
            return self.no_signal()
        ref, profile, summary = await self.read("get_top_endpoints", incident=incident)
        self.observed["paths"] = dict(
            ref=ref, items=profile["items"], truncated=profile["truncated"]
        )
        if not profile.get("affected"):
            if not slow:
                raise Stop("data_changed")
            if "current_latency_incomplete" in self.gaps:
                raise Stop("insufficient_latency")
            return self.no_signal()
        top = profile["items"][0]
        hit = profile["affected"]
        if (
            profile["total_requests"] != now["total_requests"]
            or hit["count"] != top["hits"]
        ):
            raise Stop("data_changed")
        if not slow and hit["count"] + profile["other_hits"] != now["server_errors"]:
            raise Stop("data_changed")
        control = profile["control"]
        if not control["count"]:
            self.gaps.append("no_path_control")
        if (
            hit["valid_count"] != hit["count"]
            or control["valid_count"] != control["count"]
        ):
            self.gaps.append("incomplete_timings")
        others = now["total_requests"] - top["count"]
        if others < 20:
            self.gaps.append("other_paths_sparse")
        self.observed["impact"] = dict(
            ref=ref,
            affected=hit,
            control=control,
            control_group="at_or_below_threshold" if slow else "2xx",
            networks=profile["networks"],
            other_requests=others,
            other_hits=profile["other_hits"],
            remaining_requests=now["total_requests"] - hit["count"],
            hit_rate_pct=pct(hit["count"], top["count"]),
        )
        endpoint = summary["facts"][0]["path"]
        sample = await self.examples(incident, endpoint, hit)
        if self.alert_id:
            a = self.observed["alerts"]["items"][0]
            if not any(
                (not a["path"] or a["path"] in (top["url"], r["path"]))
                and (not a["ip"] or a["ip"] == r["network"])
                and (
                    a["time"] == r["time"] if slow else a["time"][:16] == r["time"][:16]
                )
                for r in sample
            ):
                raise Stop("alert_not_correlated")
        self.location = dict(
            endpoint=top["url"],
            first=hit["first"],
            last=hit["last"],
            ref=ref,
            incident=incident,
        )
        if not slow:
            self.location["concentrated"] = (
                hit["peak_minute_hits"] >= ANOMALY_THRESHOLD["service_5xx_per_minute"]
            )
        if self.observed["examples"]["complete"]:
            self.location["sample_refs"] = list(dict.fromkeys(r["ref"] for r in sample))
            self.location["methods"] = dict(Counter(r["method"] for r in sample))
            self.location["status_codes"] = dict(
                Counter(str(r["status"]) for r in sample)
            )
        self.outcome = "localized"
        self.request_hypotheses(slow, ref, hit, control, profile["other_hits"])

    async def examples(self, incident, endpoint, hit):
        args = dict(endpoint=endpoint, incident=incident)
        rows = []
        for _ in range(2):
            ref, page, obs = await self.read("search_logs", **args)
            for r in page["items"]:
                alias = self.evidence.alias("R", r["evidence_ref"])
                rows.append(sample(r, ref, alias))
            if "cursor" not in obs:
                break
            args["cursor"] = obs["cursor"]
        rows.reverse()
        if (
            not rows
            or len(rows) != min(hit["count"], 10)
            or len({r["request"] for r in rows}) != len(rows)
            or page["truncated"] != (hit["count"] > 10)
            or rows[-1]["time"] != hit["last"]
            or (not page["truncated"] and rows[0]["time"] != hit["first"])
        ):
            raise Stop("data_changed")
        if page["truncated"]:
            self.gaps.append("sample_truncated")
        ref, check, _ = await self.read(
            "get_log_evidence", evidence_ref=rows[-1]["request"]
        )
        if check["status"] != "available":
            raise Stop("evidence_unavailable")
        item = check["item"]
        last = rows[-1]
        if check["evidence_ref"] != self.evidence.aliases[last["request"]] or any(
            item[k] != last[field]
            for k, field in (
                ("time", "time"),
                ("request_uri", "path"),
                ("request_method", "method"),
                ("status_code", "status"),
                ("response_time_ms", "ms"),
                ("client_ip", "network"),
            )
        ):
            raise Stop("data_changed")
        self.observed["examples"] = dict(
            items=rows,
            verified_request=rows[-1]["request"],
            ref=ref,
            complete=not page["truncated"],
            increasing_ms=(
                all(a["ms"] < b["ms"] for a, b in pairwise(rows))
                if len(rows) > 1 and all(r["ms"] is not None for r in rows)
                else None
            ),
        )
        return rows

    def no_signal(self):
        if self.alert_id:
            raise Stop("alert_not_correlated")
        self.outcome = "no_signal"

    def request_hypotheses(self, slow, ref, hit, control, other_hits):
        evidence = self.observed["examples"]
        counter = []
        comp = self.observed["comparison"]
        delta = comp["delta"]
        metric = "p95" if slow else "rate_5xx"
        if delta and delta[metric] is not None and delta[metric] <= 0:
            counter.append(
                dict(
                    ref=comp["ref"],
                    observation=f"全窗 {metric} 未高于前窗，削弱整体新近退化解释",
                )
            )
        if other_hits:
            counter.append(
                dict(ref=ref, observation="其他路径也有同类请求，削弱单一路径故障解释")
            )
        if control["count"]:
            counter.append(
                dict(ref=ref, observation="同路径存在对照请求，不能推断持续故障")
            )
        self.hypotheses.append(
            hypothesis(
                "应用内部异常或处理瓶颈",
                [
                    dict(
                        ref=ref,
                        observation="目标路径存在慢请求"
                        if slow
                        else "目标路径返回 5xx",
                    )
                ],
                counter,
                ["应用异常日志", "请求标识"],
                "按首末请求时间、路径和请求标识核对应用异常与处理阶段耗时",
            )
        )
        if not hit["valid_count"]:
            return
        if hit["max_ms"] <= ANOMALY_THRESHOLD["slow_response_ms"]:
            return
        support = [
            dict(
                ref=ref,
                observation="存在超阈值耗时",
            )
        ]
        if evidence["increasing_ms"]:
            support.append(dict(ref=evidence["ref"], observation="样本耗时递增"))
        opposing = []
        if control["valid_count"] and control["avg_ms"] >= hit["avg_ms"]:
            opposing.append(dict(ref=ref, observation="对照请求平均耗时不低于目标请求"))
        self.hypotheses.extend(
            [
                hypothesis(
                    "下游依赖变慢",
                    support,
                    opposing,
                    ["上游耗时", "调用链"],
                    "按时间和请求标识核对上游响应、超时和重试记录",
                ),
                hypothesis(
                    "数据库查询或连接等待增加",
                    support,
                    opposing,
                    ["SQL 耗时", "连接池指标"],
                    "按时间和请求标识关联慢 SQL、连接池排队和连接等待指标",
                ),
            ]
        )

    def traffic(self, comparison, ready):
        comp = self.observed["comparison"]
        ref = comp["ref"]
        if not ready:
            raise Stop("insufficient_baseline")
        n = comp["current"]["total_requests"]
        old = comp["baseline"]["total_requests"]
        groups = comparison["contributors"]
        peak = groups["bucket"][0]
        for key in ("path", "network"):
            for row in groups[key]:
                row["share_pct"] = pct(row["current"], n)
            for row in groups["peak_groups"][key]:
                row["share_pct"] = pct(row["current"], peak["current"])
        self.observed["contributors"] = dict(ref=ref, **groups)
        burst = peak["delta"] >= 10 and peak["current"] >= 2 * peak["baseline"]
        if n < 2 * old and not burst:
            return self.no_signal()
        if self.alert_id:
            alert = self.observed["alerts"]["items"][0]
            t = datetime.fromisoformat(alert["time"])
            bucket = peak["bucket"]
            if not any(
                row["network"] == alert["ip"] and row["delta"] > 0
                for row in groups["peak_groups"]["network"]
            ):
                raise Stop("alert_not_correlated")
            if not (
                datetime.fromisoformat(bucket["start"])
                <= t
                < datetime.fromisoformat(bucket["end"])
            ):
                raise Stop("alert_not_correlated")
        self.outcome = "localized"
        self.location = dict(
            ref=ref,
            peak=peak["bucket"],
            incident="traffic",
            basis="peak" if burst else "window",
        )
        if burst:
            groups = groups["peak_groups"]
        for key, name, missing, query in [
            (
                "path",
                "热点接口需求增加",
                "业务事件",
                "核对热点路径的活动、发布与访问记录",
            ),
            (
                "network",
                "特定网段访问增加",
                "客户端身份",
                "按网段核对代理转发、重试和访问频率，区分共享出口",
            ),
        ]:
            row = groups[key][0]
            if row["delta"] <= 0:
                continue
            self.location[key] = row[key]
            counter = []
            if row["share_pct"] < 50:
                counter.append(dict(ref=ref, observation="该组占当前请求不到一半"))
            self.hypotheses.append(
                hypothesis(
                    name,
                    [dict(ref=ref, observation=key, delta=row["delta"])],
                    counter,
                    [missing],
                    query,
                )
            )

    async def traffic_examples(self):
        endpoint = self.evidence.alias("P", self.location["path"])
        ref, page, _ = await self.read("search_logs", endpoint=endpoint)
        peak = self.location["peak"]
        rows = []
        for r in reversed(page["items"]):
            if self.location["basis"] == "peak" and not (
                datetime.fromisoformat(peak["start"])
                <= datetime.fromisoformat(r["time"])
                < datetime.fromisoformat(peak["end"])
            ):
                continue
            rows.append(sample(r, ref, self.evidence.alias("R", r["evidence_ref"])))
        if not rows:
            self.gaps.append("no_traffic_sample")
        self.observed["examples"] = dict(items=rows, ref=ref, complete=False)

    def report(self):
        if self._archived:
            return self.memory.report(self.id)
        if self.evidence is None:
            raise PermissionError
        result = super().report()
        notes = ["访问日志仅支持现象定位，根因待验证。"]
        if any(gap.endswith("_minute_gaps") for gap in self.gaps):
            notes.append("存在无请求分钟，低流量与采集中断均有可能，未采用历史差值。")
        if "other_paths_sparse" in self.gaps:
            notes.append("其他路径样本有限，无法确认其他服务全程正常。")
        if self.outcome == "no_signal":
            notes.append("当前窗口未达到技能判据，不能排除其他异常。")
        result.update(
            skill=SKILLS.get(self.focus),
            focus=self.focus,
            outcome=self.outcome,
            observed=self.observed,
            location=self.location,
            hypotheses=self.hypotheses,
            limitations=notes,
        )
        result["missing"] = list(dict.fromkeys(result["missing"] + self.gaps))
        return result
