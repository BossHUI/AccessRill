import shutil
import sqlite3

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from .deps import ok

router = APIRouter(tags=["运行状态"])


def snapshot(state):
    db = state.db
    watch = state.watch.get_stats()
    monitor = state.monitor.stats()
    store = False
    free = None
    counts = (0, 0, 0)
    try:
        free = shutil.disk_usage(db.path.parent).free
        with db.read() as c:
            counts = c.execute(
                """select coalesce(sum(imported),0),coalesce(sum(errors),0),
                coalesce(sum(removed),0) from sources left join retention on source_id=sources.id where dataset_id=?""",
                (db.dataset,),
            ).fetchone()
            store = db.worker.is_alive() and free >= 16 * 1024 * 1024
    except (OSError, sqlite3.Error):
        pass
    ready = bool(
        store
        and (not watch["files"] or (watch["running"] and not watch["error"]))
        and (not monitor["interval"] or monitor["running"])
    )
    return {
        "ready": ready,
        "storage": store,
        "dataset": db.dataset,
        "free_bytes": free,
        "queue": db.tasks.qsize(),
        "capacity": db.tasks.maxsize,
        "watch": watch,
        "monitor": monitor,
        "cleanup": state.cleanup.stats(),
        "imported": counts[0],
        "errors": counts[1],
        "retained": counts[0] - counts[2],
    }


@router.get("/healthz")
async def health():
    return {"alive": True}


@router.get("/readyz")
def ready(request: Request):
    available = snapshot(request.app.state)["ready"]
    return JSONResponse({"ready": available}, status_code=200 if available else 503)


@router.get("/api/operations")
def operations(request: Request):
    return ok(snapshot(request.app.state))


@router.get("/metrics", response_class=PlainTextResponse)
def metrics(request: Request):
    s = snapshot(request.app.state)
    watch = s["watch"]
    last = s["monitor"]["last"] or {}
    gauges = {
        "ready": s["ready"],
        "storage_ready": s["storage"],
        "free_bytes": s["free_bytes"],
        "queue_size": s["queue"],
        "pending_bytes": watch["pending_bytes"],
        "collector_errors": sum(bool(f["error"]) for f in watch["files"]),
        "possible_gap": watch["possible_gap"],
        "retained_rows": s["retained"],
        "invalid_rows": s["errors"],
        "detection_problem": last.get("status") in ("error", "partial", "busy"),
        "skipped_detail_windows": len(last.get("skipped", [])),
        "retention_pending": bool((s["cleanup"]["last"] or {}).get("pending")),
        "retention_error": bool((s["cleanup"]["last"] or {}).get("error")),
        "last_detection_hits": last.get("total", 0),
    }
    lines = []
    for key, val in gauges.items():
        name = "nginx_logs_" + key
        lines.extend(
            [f"# TYPE {name} gauge", f"{name} {int(val) if val is not None else 'NaN'}"]
        )
    return PlainTextResponse(
        "\n".join(lines) + "\n", media_type="text/plain; version=0.0.4; charset=utf-8"
    )
