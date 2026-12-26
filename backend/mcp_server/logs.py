"""Read-only tools over one logical source, including its rotated generations."""

import hmac
from typing import Literal

from pydantic import Field

from ..models import Window
from ..services import logs
from ..services.stats import pct
from .diagnostics import Incident, predicate, profile, threshold


class Ranking(Window):
    limit: int = Field(20, ge=1, le=100)


class Endpoints(Ranking):
    incident: Incident | None = Field(
        None, description="按 5xx 或慢请求数排行，并对照首位路径与其他路径"
    )
    order: Literal["count", "avg", "error", "5xx", "rate_5xx"] = "count"


class Search(logs.Page):
    endpoint: str | None = Field(None, max_length=512, description="精确匹配归一化路径")
    incident: Incident | None = None


class Evidence(Window):
    scope: Literal["day", "all"] = "all"
    evidence_ref: str = Field(
        pattern=r"^[0-9]{1,19}\.[0-9]{1,19}\.-?[0-9]{1,19}\.[0-9]{1,19}\.[0-9a-f]{32}$"
    )


def evidence_key(c):
    # Domain separation from visitor IDs. References survive process restarts.
    key = c.execute("select value from metadata where key='visitor_key'").fetchone()[0]
    return hmac.digest(key, b"AccessRill/log-evidence/v1", "sha256")


def signature(key, ref):
    return hmac.digest(key, ref.encode(), "sha256")[:16].hex()


def search_logs(s):
    """按时间、方法、路径子串、状态码检索脱敏请求。用 next_cursor 翻页，保留 evidence_ref 供回查。"""
    extra = [("normalized_path=?", s.q.endpoint)]
    if s.q.incident:
        extra.append((predicate(s.q.incident), threshold(s.q.incident)))
    result = logs.search(s, include_offset=True, extra=extra)
    key = evidence_key(s.c)
    for item in result["items"]:
        ref = f"{item['source_id']}.{item.pop('start_offset')}.{item['timestamp']}.{item['id']}"
        item["evidence_ref"] = ref + "." + signature(key, ref)
    result["truncated"] = result["next_cursor"] is not None
    return result


def get_log_evidence(s):
    """回查 search_logs 返回的一个 evidence_ref。已清理的明细标为 expired。"""
    return resolve_evidence(
        s.c,
        s.values,
        s.q.evidence_ref,
        s.start if s.q.start_time or s.q.scope == "day" else None,
        s.end if s.q.end_time or s.q.scope == "day" else None,
    )


def resolve_evidence(c, source_scope, evidence_ref, start, end, *, cutoff=None):
    """Resolve one signed request within an authorized read snapshot."""
    ref, tag = evidence_ref.rsplit(".", 1)
    if not hmac.compare_digest(signature(evidence_key(c), ref), tag):
        raise ValueError("证据引用无效")
    source, offset, ts, row_id = map(int, ref.split("."))
    # Explicit bounds also apply to evidence. Default "all" can cover expired rows.
    if (start is not None and ts < start) or (end is not None and ts >= end):
        raise PermissionError
    # Never match by reusable SQLite rowid alone.
    allowed = c.execute(
        "select id from sources where dataset_id=? and source_key=? and id=?",
        (*source_scope, source),
    ).fetchone()
    if not allowed:
        raise PermissionError
    if cutoff is not None and ts < cutoff:
        return dict(evidence_ref=evidence_ref, status="expired", item=None)
    row = c.execute(
        f"select {logs.FIELDS} from logs where source_id=? and start_offset=? and timestamp=? and id=?",
        (source, offset, ts, row_id),
    ).fetchone()
    status = "available"
    if row is None:
        removed = c.execute(
            "select 1 from retention where source_id=? and removed>0", (source,)
        ).fetchone()
        status = "expired" if removed else "missing"
    return {
        "evidence_ref": evidence_ref,
        "status": status,
        "item": logs.redact(row) if row else None,
    }


def get_traffic_stats(s):
    """返回流量概览、QPS、独立 IP 与分桶趋势。默认窗口为来源最新记录所在日。"""
    return {**s.get_traffic_overview(), **s.get_time_distribution()}


def get_top_endpoints(s):
    """按归一化路径排行。error 含所有 4xx 与 5xx，5xx 按数量，rate_5xx 按占比，avg 按平均耗时。"""
    if s.q.incident:
        return profile(s)
    rows = s.get_top_urls(s.q.limit + 1, s.q.order)["urls"]
    return {"items": rows[: s.q.limit], "truncated": len(rows) > s.q.limit}


def get_top_clients(s):
    """按独立客户端统计请求数和占比，展示时掩码。不同客户端可能显示为相同网段。"""
    n = s.rows("count(*)").fetchone()[0]
    rows = s.get_top_ips(s.q.limit + 1, include_methods=False)["ips"]
    return {
        "total_requests": n,
        "truncated": len(rows) > s.q.limit,
        "items": [
            {"ip": r["ip"], "count": r["count"], "percentage": pct(r["count"], n)}
            for r in rows[: s.q.limit]
        ],
    }
