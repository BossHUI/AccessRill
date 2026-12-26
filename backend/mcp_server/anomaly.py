import json
from collections import Counter
from typing import Literal

from pydantic import Field

from ..models import AlertStatus
from ..services import anomaly
from ..services.stats import iso
from .logs import Ranking


class Alerts(Ranking):
    alert_id: int | None = Field(None, gt=0, lt=2**63)
    status: AlertStatus | None = None
    type: str | None = Field(None, pattern=r"^[a-z0-9_]{1,48}$")
    severity: Literal["low", "medium", "high"] | None = None
    cursor: str | None = Field(None, pattern=r"^-?\d{1,19}\.\d{1,19}$")


def detect_anomalies(s):
    """只读检测当前窗口，列出命中总数、各类数量、部分命中和基线可用性。不会保存告警。"""
    hits, ready = anomaly.detection(s)
    return {
        "total": len(hits),
        "counts": dict(Counter(r[2] for r in hits)),
        "baseline": "ready" if ready else "insufficient_data",
        "truncated": len(hits) > s.q.limit,
        "items": [
            dict(type=kind, severity=severity, time=iso(t), **json.loads(details))
            for _, _, kind, severity, t, details in hits[: s.q.limit]
        ],
    }


def get_alerts(s):
    """分页查询当前来源已保存的告警，按类型、级别和状态筛选。全站告警不归入单个来源。"""
    q = s.q
    result = anomaly.alerts(
        s, q.status, q.type, q.severity, q.limit, q.cursor, alert_id=q.alert_id
    )
    result["truncated"] = result["next_cursor"] is not None
    return result
