"""Shared access-log filters, keyset pagination and redaction."""

from pydantic import Field

from ..log_parser import mask
from ..models import Window
from .stats import iso


class Filters(Window):
    status_code: int | None = Field(None, ge=100, le=599)
    method: str | None = Field(None, pattern="^[A-Z]{1,24}$")
    path: str | None = Field(None, max_length=128)


class Page(Filters):
    limit: int = Field(50, ge=1, le=100)
    cursor: str | None = Field(None, pattern=r"^-?\d{1,19}\.\d{1,19}$")


FIELDS = "id,timestamp,source_id,client_ip,request_method,request_uri,status_code,response_time_ms,bytes_sent"


def redact(row):
    item = dict(row)
    item["client_ip"] = mask(item["client_ip"])
    item["time"] = iso(item["timestamp"])
    return item


def records(s, limit, cursor=None, *, include_offset=False, extra=()):
    q = s.q
    conditions = []
    args = []
    for sql, val in (
        ("status_code=?", q.status_code),
        ("request_method=?", q.method),
        ("instr(request_uri,?)>0", q.path),
        *extra,
    ):
        if val is not None:
            conditions.append(sql)
            args.append(val)
    if cursor:
        ts, i = map(int, cursor.split("."))
        if not (-(2**63) <= ts < 2**63 and 0 < i < 2**63):
            raise ValueError("游标无效")
        conditions.append("(timestamp,id)<(?,?)")
        args.extend((ts, i))
    suffix = (
        "".join(" and " + v for v in conditions)
        + " order by timestamp desc,id desc limit ?"
    )
    fields = FIELDS + (",start_offset" if include_offset else "")
    for row in s.rows(fields, suffix, (*args, limit + 1)):
        yield redact(row)


def search(s, *, include_offset=False, extra=()):
    q = s.q
    rows = list(
        records(s, q.limit, q.cursor, include_offset=include_offset, extra=extra)
    )
    cursor = None
    if len(rows) > q.limit:
        rows.pop()
        cursor = f"{rows[-1]['timestamp']}.{rows[-1]['id']}"
    return {"items": rows, "next_cursor": cursor, "time_range": s.range}
