"""Source-scoped, opt-in SQLite incident history for trusted local callers."""

import hmac
import json
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta

from ..mcp_server.logs import evidence_key, resolve_evidence
from .guardrails import Scope
from .report import attach_requests, millis, prioritize, request_view, snapshot

SCHEMA = (
    """create table tasks(
        seq integer primary key autoincrement, task_id text unique not null,
        dataset text not null, source text not null, saved integer not null,
        state text not null, body text not null)""",
    """create index history on tasks(dataset,source,saved)""",
    """create table incidents(
        task_id text primary key references tasks(task_id) on delete cascade,
        kind text not null, endpoint text, first_ms integer not null, last_ms integer not null)""",
    """create index similar on incidents(kind,endpoint,first_ms)""",
    """create table evidence(
        id integer primary key autoincrement,
        task_id text not null references tasks(task_id) on delete cascade,
        alias text not null, query_ref text not null, locator text not null,
        digest blob not null, unique(task_id,alias))""",
    """create table reviews(
        task_id text not null references incidents(task_id) on delete cascade,
        version integer not null, operation text not null, actor text not null,
        reviewed_at text not null, action text not null, result text not null,
        basis text not null, cause text, candidate text, primary key(task_id,version))""",
)
APP_ID = 0x41524D31


def now():
    return datetime.now(UTC)


def note(value):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 512
        or not value.isprintable()
        or re.search(
            r"(?i)://|[?#]|(?:token|password|secret|authorization|cookie|key)\s*[:=]|\b(?:\d{1,3}\.){3}\d{1,3}\b",
            value,
        )
    ):
        raise ValueError("请提供简短脱敏记录")
    return value.strip()


class Memory:
    """Bind a trusted reader and caller. Review requires a separate grant."""

    def __init__(self, reader, actor, *, authorize=None, can_review=None, days=None):
        if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", actor):
            raise ValueError("操作者无效")
        self.reader, self.actor = reader, actor
        self.authorize, self.can_review = authorize, can_review
        self.days = (
            int(os.getenv("NGX_AGENT_MEMORY_DAYS", "0")) if days is None else days
        )
        if type(self.days) is not int or not 0 <= self.days <= 36500:
            raise ValueError("保留期无效")
        db = reader.settings.db.resolve()
        self.path = db.with_name(db.name + ".agent.db")
        with reader.snapshot() as logs:
            self.partition = self._identity(logs)
        if self.path.exists():
            with self._connect() as c:
                if (
                    c.execute("pragma application_id").fetchone()[0] == APP_ID
                    and c.execute("pragma user_version").fetchone()[0] == 1
                ):
                    return
        with self._connect(write=True) as c:
            app = c.execute("pragma application_id").fetchone()[0]
            version = c.execute("pragma user_version").fetchone()[0]
            if (
                not app
                and not version
                and not c.execute("select 1 from sqlite_master").fetchone()
            ):
                for sql in SCHEMA:
                    c.execute(sql)
                c.execute(f"pragma application_id={APP_ID}")
                c.execute("pragma user_version=1")
            elif (app, version) != (APP_ID, 1):
                raise ValueError("记忆数据库格式错误")

    def _identity(self, logs):
        r = self.reader
        if r.authorized_key(logs) != r.source_key:
            raise PermissionError
        # Do not persist source paths or the log database secret.
        key = hmac.digest(
            evidence_key(logs), b"incident-source/" + r.source_key.encode(), "sha256"
        )
        return r.dataset, key.hex()

    @contextmanager
    def _connect(self, *, write=False):
        with closing(sqlite3.connect(self.path, timeout=5)) as c, c:
            c.row_factory = sqlite3.Row
            c.execute("pragma foreign_keys=on")
            c.execute("begin immediate" if write else "begin")
            yield c

    @contextmanager
    def _session(self, *, write=False):
        with self._connect(write=write) as c, self.reader.snapshot() as logs:
            if self._identity(logs) != self.partition:
                raise PermissionError
            if write and self.days:
                c.execute(
                    "delete from tasks where dataset=? and source=? and saved<?",
                    (*self.partition, self._cutoff()),
                )
            yield c, logs

    def _cutoff(self):
        return (
            int((now() - timedelta(days=self.days)).timestamp() * 1000)
            if self.days
            else 0
        )

    def _scope(self, report, logs):
        scope = Scope.model_validate(dict(report["scope"], actor=self.actor))
        row = logs.execute(
            "select source_key from sources where dataset_id=? and id=?",
            (self.reader.dataset, scope.source_id),
        ).fetchone()
        if (
            not row
            or row[0] != self.reader.source_key
            or (self.authorize and not self.authorize(scope))
        ):
            raise PermissionError
        return scope

    def _save(self, task, result):
        if task.reader is not self.reader or task.scope.actor != self.actor:
            raise PermissionError
        report, links = snapshot(result)
        with self._session(write=True) as (c, logs):
            self._scope(report, logs)
            saved = now()
            report["saved_at"] = saved.isoformat()
            c.execute(
                "insert into tasks(task_id,dataset,source,saved,state,body) values(?,?,?,?,?,?)",
                (
                    task.id,
                    *self.partition,
                    int(saved.timestamp() * 1000),
                    report["state"],
                    json.dumps(report, ensure_ascii=False, allow_nan=False),
                ),
            )
            c.executemany(
                "insert into evidence(task_id,alias,query_ref,locator,digest) values(?,?,?,?,?)",
                [(task.id, *link) for link in links],
            )
            if report.get("incident_type"):
                c.execute(
                    "insert into incidents values(?,?,?,?,?)",
                    (
                        task.id,
                        report["incident_type"],
                        report["endpoint"],
                        millis(report["first"]),
                        millis(report["last"]),
                    ),
                )
        return self.report(task.id)

    def _requests(self, c, logs, scope, task_id):
        days = self.reader.settings.detail_days if self.reader.dataset == "live" else 0
        cutoff = (
            int((now() - timedelta(days=days)).timestamp() * 1000) if days else None
        )
        start, end = (
            round(t.timestamp() * 1000) for t in (scope.start_time, scope.end_time)
        )
        for link in c.execute(
            "select * from evidence where task_id=? order by id", (task_id,)
        ):
            try:
                raw = resolve_evidence(
                    logs,
                    (self.reader.dataset, self.reader.source_key),
                    link["locator"],
                    start,
                    end,
                    cutoff=cutoff,
                )
            except (ValueError, OverflowError):
                raw = dict(status="invalid", item=None)
            yield request_view(link, raw)

    def _load(self, c, logs, task_id):
        row = c.execute(
            """select seq,body from tasks where task_id=? and dataset=?
                         and source=? and saved>=?""",
            (task_id, *self.partition, self._cutoff()),
        ).fetchone()
        if not row:
            raise LookupError("报告不可用")
        report = json.loads(row["body"])
        scope = self._scope(report, logs)
        requests = list(self._requests(c, logs, scope, task_id))
        attach_requests(report, requests)
        version = c.execute(
            "select coalesce(max(version),0) from reviews where task_id=?", (task_id,)
        ).fetchone()[0]
        last = c.execute(
            "select * from reviews where task_id=? and operation!='note' order by version desc limit 1",
            (task_id,),
        ).fetchone()
        status = "pending"
        if last:
            if last["operation"] == "revoke":
                status = "revoked"
            elif report["evidence_valid"]:
                status = "confirmed"
                report["confirmed_root_cause"] = last["cause"]
                report["limitations"][0] = (
                    "访问日志仅支持现象定位，根因依据见人工确认记录。"
                )
            else:
                status = "invalidated"
        report.update(
            version=version,
            decision_version=last["version"] if last else None,
            verification_status=status,
            candidate=last["candidate"] if status == "confirmed" else None,
        )
        return row["seq"], scope, report, requests

    def _search(
        self, c, logs, kind, endpoint, start, end, before, limit, *, latest=None
    ):
        # A run of unreviewed diagnoses must not bury a verified precedent.
        rows = c.execute(
            """select t.task_id from tasks t join incidents i using(task_id)
            where t.dataset=? and t.source=? and t.saved>=? and t.seq<?
            and i.kind=? and i.endpoint is ? and i.first_ms>=? and i.first_ms<?
            and i.first_ms<=? and (i.last_ms<? or (i.kind='traffic_spike' and i.last_ms=?))
            order by coalesce((select operation!='revoke' from reviews r
              where r.task_id=t.task_id and operation!='note' order by version desc limit 1),0) desc,
              i.first_ms desc,t.seq desc limit 30""",
            (
                *self.partition,
                self._cutoff(),
                before,
                kind,
                endpoint,
                start,
                end,
                latest if latest is not None else end,
                end,
                end,
            ),
        )
        events = []
        for row in rows:
            try:
                _, _, report, _ = self._load(c, logs, row[0])
            except (PermissionError, LookupError):
                continue
            event = {
                k: report[k]
                for k in (
                    "task_id",
                    "incident_type",
                    "endpoint",
                    "first",
                    "last",
                    "symptoms",
                    "version",
                    "verification_status",
                    "confirmed_root_cause",
                    "candidate",
                    "evidence_ids",
                )
            }
            event["skill_version"] = report["scope"]["skill_version"]
            if event["verification_status"] == "confirmed":
                event["version"] = report["decision_version"]
                review = c.execute(
                    """select actor,reviewed_at,basis,action,result from reviews
                    where task_id=? and version=?""",
                    (row[0], event["version"]),
                ).fetchone()
                event["verification"] = dict(review)
            events.append(event)
            if len(events) >= limit:
                break
        return events

    def search(self, kind, endpoint, start, end, *, limit=5):
        window = Scope(
            actor=self.actor,
            source_id=self.reader.source_id,
            start_time=start,
            end_time=end,
        )
        if not 1 <= limit <= 20:
            raise ValueError("数量无效")
        with self._session() as (c, logs):
            return self._search(
                c,
                logs,
                kind,
                endpoint,
                round(window.start_time.timestamp() * 1000),
                round(window.end_time.timestamp() * 1000),
                2**63 - 1,
                limit,
            )

    def recent(self):
        """List saved runs, including partial ones, without resolving every sample."""
        with self._session() as (c, logs):
            rows = c.execute(
                """select body from tasks where dataset=? and source=? and saved>=?
                   order by seq desc limit 20""",
                (*self.partition, self._cutoff()),
            )
            result = []
            for row in rows:
                report = json.loads(row[0])
                try:
                    self._scope(report, logs)
                except PermissionError:
                    continue
                result.append(
                    {
                        key: report.get(key)
                        for key in (
                            "task_id",
                            "saved_at",
                            "skill",
                            "state",
                            "endpoint",
                            "scope",
                        )
                    }
                )
            return result

    def report(self, task_id):
        with self._session() as (c, logs):
            seq, scope, report, _ = self._load(c, logs, task_id)
            history = []
            if report.get("incident_type"):
                history = self._search(
                    c,
                    logs,
                    report["incident_type"],
                    report["endpoint"],
                    -(2**63),
                    round(scope.end_time.timestamp() * 1000),
                    seq,
                    5,
                    latest=millis(report["first"]),
                )
            prioritize(report, history)
            report["review_history"] = [
                dict(
                    r,
                    active=r["version"] == report["decision_version"]
                    and report["verification_status"] == "confirmed",
                )
                for r in c.execute(
                    "select * from reviews where task_id=? order by version", (task_id,)
                )
            ]
            return report

    def evidence(self, task_id, evidence_id):
        with self._session() as (c, logs):
            _, _, _, requests = self._load(c, logs, task_id)
            for r in requests:
                if r["evidence_id"] == evidence_id:
                    return r
            raise LookupError("证据不可用")

    def review(
        self,
        task_id,
        operation,
        version,
        *,
        action,
        result,
        basis,
        cause=None,
        candidate=None,
    ):
        with self._session(write=True) as (c, logs):
            _, scope, report, _ = self._load(c, logs, task_id)
            if not self.can_review or not self.can_review(scope):
                raise PermissionError
            if type(version) is not int or version != report["version"]:
                raise ValueError("确认版本已变更")
            status = report["verification_status"]
            if operation == "note":
                if not report.get("incident_type") or cause or candidate:
                    raise ValueError("处理记录无效")
                cause = candidate = None
            elif operation == "revoke":
                if status not in ("confirmed", "invalidated") or cause or candidate:
                    raise ValueError("无法撤销")
                cause = candidate = None
            elif operation in ("confirm", "correct"):
                if not report.get("incident_type") or not report["evidence_valid"]:
                    raise ValueError("缺少有效证据")
                if (operation == "correct") != (status == "confirmed"):
                    raise ValueError("确认状态不匹配")
                cause = note(cause)
                names = [h["candidate"] for h in report["hypotheses"]]
                if candidate is not None and candidate not in names:
                    raise ValueError("候选原因不可用")
                if cause in names and candidate is None:
                    candidate = cause
            else:
                raise ValueError("确认操作无效")
            c.execute(
                "insert into reviews values(?,?,?,?,?,?,?,?,?,?)",
                (
                    task_id,
                    version + 1,
                    operation,
                    self.actor,
                    now().isoformat(),
                    note(action),
                    note(result),
                    note(basis),
                    cause,
                    candidate,
                ),
            )
        return self.report(task_id)
