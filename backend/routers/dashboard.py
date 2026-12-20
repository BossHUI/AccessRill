from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Request

from ..models import Window
from ..services.anomaly import alerts
from ..services.stats import StatsService
from .deps import Range, ok, query

router = APIRouter(prefix="/api/dashboard", tags=["仪表盘"])


@router.get("/overview")
def overview(request: Request, q: Range):
    def load(s):
        return dict(
            **s.get_traffic_overview(),
            **s.get_time_distribution(),
            codes=s.codes(),
            urls=s.get_top_urls(10)["urls"],
            alerts=alerts(s, "open", limit=5),
        )

    return query(request, q, load, True)


@router.get("/realtime")
def realtime(request: Request, q: Range):
    now = datetime.now(UTC)
    db = request.app.state.db
    with db.read() as c:
        s = StatsService(
            c,
            db,
            Window(
                source_id=q.source_id,
                start_time=now - timedelta(minutes=5),
                end_time=now,
                granularity="minute",
            ),
        )
        return ok(
            dict(
                **s.get_traffic_overview(),
                **s.get_time_distribution(),
                codes=s.codes(),
                urls=s.get_top_urls(10)["urls"],
                alerts=alerts(s, "open", limit=5),
            )
        )
