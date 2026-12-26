import csv
import io
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

from ..access import require_admin
from ..services.logs import Filters, Page, records, search
from ..services.stats import StatsService
from .deps import exclusive, ok

router = APIRouter(prefix="/api/logs", tags=["日志检索"])
EXPORT_LIMIT = 5000


@router.get("")
def logs(request: Request, q: Annotated[Page, Query()]):
    db = request.app.state.db
    with db.read() as c:
        return ok(search(StatsService(c, db, q)))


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
