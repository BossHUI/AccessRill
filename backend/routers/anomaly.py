from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Request

from ..models import AlertStatus, Window
from ..services import anomaly
from ..services.stats import StatsService
from .deps import Limit, Range, exclusive, ok

router = APIRouter(prefix="/api/anomaly", tags=["告警"])


@router.post("/detect")
def detect(request: Request, q: Range):
    db = request.app.state.db
    with exclusive(db):
        with db.read() as c:
            result = anomaly.detection(StatsService(c, db, q))
        return ok(anomaly.store(db, *result))


@router.get("/alerts")
def alerts(
    request: Request,
    q: Annotated[Window, Depends()],
    status: AlertStatus | None = None,
    type: str | None = None,
    severity: Literal["low", "medium", "high"] | None = None,
    limit: Limit = 20,
    cursor: str | None = None,
):
    db = request.app.state.db
    with db.read() as c:
        return ok(
            anomaly.alerts(
                StatsService(c, db, q), status, type, severity, limit, cursor
            )
        )


@router.post("/alerts/{id}/resolve")
def resolve(request: Request, id: Annotated[int, Path(gt=0, le=2**63 - 1)]):
    db = request.app.state.db
    changed = db.write(
        lambda c: (
            c.execute(
                """update anomaly_alerts set status='resolved',
        resolved_at=coalesce(resolved_at,current_timestamp) where id=? and dataset_id=?""",
                (id, db.dataset),
            ).rowcount
        )
    )
    if not changed:
        raise HTTPException(404, "告警不存在")
    return ok({"id": id, "status": "resolved"})
