from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Request

from ..rollup import scope
from ..services.stats import StatsService
from .deps import Range, exclusive, ok

router = APIRouter(prefix="/api/reports", tags=["流量报告"])


@router.get("/visitors")
def visitors(request: Request, q: Range):
    db = request.app.state.db
    with exclusive(db), db.read() as c:
        s = StatsService(c, db, q)
        totals = dict(
            s.rows("""count(*) requests, count(distinct client_ip) ips,
            count(is_page) classified, sum(is_page) pv, count(browser) with_ua,
            count(visitor) identifiable, count(distinct visitor) uv""").fetchone()
        )
        if not totals["identifiable"]:
            totals["uv"] = None
        sections = []
        for key, title in [
            ("browser", "浏览器"),
            ("os_family", "操作系统"),
            ("device", "设备"),
            ("referrer", "来源域名"),
            ("region", "地区"),
        ]:
            rows = s.rows(
                f"{key} as label,count(*) as n",
                f"and {key} is not null group by {key} order by n desc,label limit 10",
            )
            sections.append(
                {"key": key, "title": title, "rows": [dict(r) for r in rows]}
            )
        return ok({**totals, "sections": sections, "time_range": s.range})


@router.get("/daily")
def daily(request: Request, q: Range):
    db = request.app.state.db
    zone = db.settings.zone or UTC
    offset = int(zone.utcoffset(None).total_seconds() / 60)
    with db.read() as c:
        where, args = scope(c, db, q.source_id)
        newest = c.execute(
            "select max(minute) from minutes where " + where, args
        ).fetchone()[0]
        latest = (
            datetime.fromtimestamp(newest * 60, UTC) if newest is not None else None
        )
        if q.scope == "day" and not q.start_time and not q.end_time and latest:
            day = latest.astimezone(zone).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            low, high = day, day + timedelta(days=1)
        else:
            low, high = q.start_time, q.end_time
        for bound, op in [(low, ">="), (high, "<")]:
            if bound:
                if bound.second or bound.microsecond:
                    raise ValueError("日报请使用整分钟时间边界")
                where += " and minute" + op + "?"
                args.append(int(bound.timestamp() / 60))
        rows = c.execute(
            """select date((minute+?)*60,'unixepoch') as day,
            sum(requests) requests,sum(client_errors) errors4,sum(server_errors) errors5,
            sum(timed) timed,sum(elapsed)/nullif(sum(timed),0) avg_ms,
            count(distinct minute) observed from minutes where """
            + where
            + " group by day order by day desc limit 367",
            (offset, *args),
        )
        days = [dict(r) for r in rows]
        if len(days) > 366:
            raise ValueError("日报最多展示 366 个有记录的日期，请缩小范围")
        return ok(
            {"days": days, "time_range": {"latest": latest, "offset_minutes": offset}}
        )
