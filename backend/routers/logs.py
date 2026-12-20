import csv
import io
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import Field

from ..access import require_admin
from ..log_parser import mask
from ..models import Window
from ..services.stats import StatsService, iso
from .deps import exclusive, ok

router = APIRouter(prefix="/api/logs", tags=["日志检索"])
EXPORT_LIMIT = 5000


class Filters(Window):
    status_code: int | None = Field(None, ge=100, le=599)
    method: str | None = Field(None, pattern="^[A-Z]{1,24}$")
    path: str | None = Field(None, max_length=128)


class Page(Filters):
    limit: int = Field(50, ge=1, le=100)
    cursor: str | None = Field(None, pattern=r"^-?\d{1,19}\.\d{1,19}$")


def records(s, limit, cursor=None):
    q = s.q
    conditions = []
    args = []
    for sql, val in (
        ("status_code=?", q.status_code),
        ("request_method=?", q.method),
        ("instr(request_uri,?)>0", q.path),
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
    for row in s.rows(
        "id,timestamp,source_id,client_ip,request_method,request_uri,status_code,response_time_ms,bytes_sent",
        suffix,
        (*args, limit + 1),
    ):
        item = dict(row)
        item["client_ip"] = mask(item["client_ip"])
        item["time"] = iso(item["timestamp"])
        yield item


@router.get("")
def logs(request: Request, q: Annotated[Page, Query()]):
    db = request.app.state.db
    with db.read() as c:
        s = StatsService(c, db, q)
        rows = list(records(s, q.limit, q.cursor))
        cursor = None
        if len(rows) > q.limit:
            rows.pop()
            cursor = f"{rows[-1]['timestamp']}.{rows[-1]['id']}"
        return ok({"items": rows, "next_cursor": cursor, "time_range": s.range})


@router.get(
    "/export",
    dependencies=[Depends(require_admin)],
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}}},
)
def export(request: Request, q: Annotated[Filters, Query()]):
    # Bounded buffer. Release the SQLite snapshot before transmitting to a slow client.
    db = request.app.state.db
    fields = (
        "time",
        "source_id",
        "client_ip",
        "request_method",
        "request_uri",
        "status_code",
        "response_time_ms",
        "bytes_sent",
    )
    with (
        exclusive(db),
        db.read() as c,
        io.BytesIO() as buf,
        io.TextIOWrapper(buf, encoding="utf-8-sig", newline="") as out,
    ):
        writer = csv.writer(out)
        writer.writerow(fields)
        for n, item in enumerate(records(StatsService(c, db, q), EXPORT_LIMIT)):
            if n >= EXPORT_LIMIT:
                raise ValueError(f"导出超过 {EXPORT_LIMIT} 条，请缩小查询范围")
            writer.writerow(safe_cell(item[k]) for k in fields)
        out.flush()
        return Response(
            buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="nginx-logs.csv"'},
        )


def safe_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value
