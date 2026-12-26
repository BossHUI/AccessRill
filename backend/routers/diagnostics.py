"""Opt-in web access to source-bound skills. Jobs belong to the ASGI event loop."""

import asyncio
import logging
import os
from collections import OrderedDict
from contextlib import contextmanager
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ..access import require_admin
from ..agent.guardrails import Budget, Scope
from ..agent.memory import Memory
from ..agent.planner import SkillTask
from ..agent.providers import ChatModel
from ..database import Busy
from ..mcp_server.server import Reader
from .deps import ok

router = APIRouter(prefix="/api/diagnostics", tags=["智能诊断"])
Source = Annotated[int, Query(gt=0, lt=2**63)]


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source_id: int = Field(gt=0, lt=2**63)
    start_time: str
    end_time: str
    granularity: Literal["minute", "hour", "day"] = "hour"
    question: str | None = Field(None, max_length=512)
    skill: str | None = None
    alert_id: int | None = None
    mode: Literal["rules", "local", "cloud"]


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    operation: Literal["confirm", "correct", "revoke", "note"]
    version: int = Field(ge=0)
    action: str
    result: str
    basis: str
    cause: str | None = None
    candidate: str | None = None


@contextmanager
def authorized():
    try:
        yield
    except (PermissionError, LookupError):
        raise HTTPException(404, "来源、任务或证据不可用") from None


class Workbench:
    router = router

    def __init__(self, settings, mode):
        if mode not in ("rules", "local", "cloud"):
            raise ValueError
        self.settings = settings
        self.days = int(os.getenv("NGX_AGENT_MEMORY_DAYS", "0"))
        if not 0 <= self.days <= 36500:
            raise ValueError
        self.budget = Budget(
            cost_microusd=int(os.getenv("NGX_AGENT_COST_MICROUSD", "0"))
        )
        self.model = None
        self.warning = None
        if mode != "rules":
            try:
                if mode == "cloud" and not self.budget.cost_microusd:
                    raise ValueError
                self.model = ChatModel.configured(mode)
            except (ValueError, KeyError, httpx.InvalidURL):
                self.warning = "模型配置或费用上限无效，仅可运行本地技能。"
        self.active = {}
        self.failures = OrderedDict()

    def memory(self, request, source_id):
        actor = request.state.username
        admin = request.state.role == "admin"
        reader = Reader(self.settings, source_id)
        return Memory(
            reader,
            actor,
            days=self.days,
            authorize=lambda s: s.actor == actor and s.source_id == source_id,
            can_review=lambda s: admin,
        )

    async def run(self, task):
        try:
            result = await task.run()
            if result.get("reason") == "access_denied":
                raise PermissionError
        except Exception as exc:
            # No raw exceptions, locators or model responses in status or logs.
            logging.getLogger(__name__).warning("诊断归档失败 %s", type(exc).__name__)
            self.failures[task.id] = (task.scope.source_id, task.scope.actor)
            if len(self.failures) > 64:
                self.failures.popitem(last=False)
        finally:
            self.active.pop(task.id, None)

    def start(self, task):
        if len(self.active) >= 4 or any(
            t.scope.actor == task.scope.actor for t, _ in self.active.values()
        ):
            raise Busy
        self.active[task.id] = task, asyncio.create_task(self.run(task))

    async def close(self):
        pending = []
        for task, future in self.active.values():
            task.cancel()
            pending.append(future)
        await asyncio.gather(*pending)


def workbench(request: Request):
    return request.app.state.workbench


Board = Annotated[Workbench, Depends(workbench)]


def memory(request: Request, board: Board, source_id: Source):
    with authorized():
        return board.memory(request, source_id)


Store = Annotated[Memory, Depends(memory)]


@router.get("/config")
def config(board: Board):
    return ok(
        dict(
            mode=board.model.mode if board.model else "rules",
            budget=board.budget,
            days=board.days,
            warning=board.warning,
        )
    )


@router.post("/tasks", dependencies=[Depends(require_admin)])
async def start(request: Request, board: Board, body: Start):
    if body.mode != "rules" and (not board.model or body.mode != board.model.mode):
        raise ValueError("该模型模式未启用，请刷新配置")
    scope = Scope(
        actor=request.state.username,
        skill_version="diagnostics-v1",
        **body.model_dump(
            include={"source_id", "granularity", "start_time", "end_time"}
        ),
    )
    with authorized():
        store = await asyncio.to_thread(board.memory, request, body.source_id)
        task = SkillTask(
            store.reader,
            scope,
            question=body.question,
            alert_id=body.alert_id,
            skill=body.skill,
            budget=board.budget,
            memory=store,
            model=board.model if body.mode != "rules" else None,
        )
    board.start(task)
    return ok(dict(task_id=task.id))


@router.get("/tasks")
async def history(board: Board, store: Store):
    with authorized():
        saved = await asyncio.to_thread(store.recent)
    live = [
        dict(task_id=t.id, scope=t.scope, state=t.state)
        for t, _ in board.active.values()
        if t.scope.actor == store.actor
        and t.memory.partition == store.partition
        and t.scope.source_id == store.reader.source_id
    ]
    return ok(dict(active=live, recent=saved))


def owned(board, store, task_id):
    pair = board.active.get(task_id)
    if pair:
        task = pair[0]
        if (
            task.scope.actor != store.actor
            or task.memory.partition != store.partition
            or task.scope.source_id != store.reader.source_id
        ):
            raise HTTPException(404, "任务不可用")
        return task


@router.get("/tasks/{task_id}")
async def report(board: Board, store: Store, task_id: str):
    task = owned(board, store, task_id)
    if task:
        # Never expose working request samples or the signed reference table.
        data = task.report()
        data = {
            k: data[k]
            for k in (
                "task_id",
                "state",
                "scope",
                "skill",
                "mode",
                "trace",
                "budget",
                "usage",
                "elapsed_ms",
            )
        }
        if task.state not in ("created", "running", "paused", "cancelling"):
            data["state"] = "saving"
    else:
        if board.failures.get(task_id) == (store.reader.source_id, store.actor):
            raise HTTPException(403, "诊断保存失败，请检查权限与记忆库")
        with authorized():
            data = await asyncio.to_thread(store.report, task_id)
        data.pop("references", None)
    return ok(data)


@router.post(
    "/tasks/{task_id}/control/{operation}", dependencies=[Depends(require_admin)]
)
async def control(
    board: Board,
    store: Store,
    task_id: str,
    operation: Literal["pause", "resume", "cancel"],
):
    task = owned(board, store, task_id)
    if not task:
        raise HTTPException(404, "任务已结束或不可用")
    {"pause": task.pause, "resume": task.resume, "cancel": task.cancel}[operation]()
    return ok(task.state)


@router.get("/tasks/{task_id}/evidence/{evidence_id}")
def evidence(store: Store, task_id: str, evidence_id: int):
    with authorized():
        return ok(store.evidence(task_id, evidence_id))


@router.post("/tasks/{task_id}/review", dependencies=[Depends(require_admin)])
def review(store: Store, task_id: str, body: Review):
    with authorized():
        result = store.review(task_id, **body.model_dump())
        result.pop("references", None)
        return ok(result)
