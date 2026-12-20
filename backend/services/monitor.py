import logging
import threading
from datetime import UTC, datetime, timedelta

from ..database import Busy
from ..models import Window
from ..routers.deps import exclusive
from . import anomaly
from .stats import StatsService, iso


class Monitor:
    def __init__(self, db):
        self.db = db
        self.interval = db.settings.detect_seconds
        self.done = threading.Event()
        self.thread = None
        self.last = None

    def start(self):
        if self.interval:
            self.thread = threading.Thread(
                name="nginx-monitor", target=self.run, daemon=True
            )
            self.thread.start()

    def stop(self):
        self.done.set()
        if self.thread:
            self.thread.join()

    def run(self):
        while not self.done.is_set():
            self.check()
            self.done.wait(self.interval)

    def check(self, now=None):
        now = now or datetime.now(UTC)
        start = now - timedelta(minutes=5)
        result = {
            "time": now.isoformat(),
            "inserted": 0,
            "total": 0,
            "skipped": [],
            "baseline": "insufficient_data",
        }
        try:
            with exclusive(self.db):
                stop = now
                while start < now:
                    query = Window(start_time=start, end_time=stop)
                    with self.db.read() as c:
                        s = StatsService(c, self.db, query)
                        try:
                            hits, baseline = anomaly.detection(s)
                        except anomaly.DetailLimit:
                            boundary = start.replace(
                                second=0, microsecond=0
                            ) + timedelta(minutes=1)
                            if stop > boundary:
                                stop = boundary
                                continue
                            hits, baseline = anomaly.detection(s, service_only=True)
                            result["skipped"].append([iso(s.start), iso(s.end)])
                    stored = anomaly.store(self.db, hits, baseline)
                    result["total"] += stored["total"]
                    result["inserted"] += stored["inserted"]
                    result["baseline"] = stored["baseline"]
                    start = stop
                    stop = min(now, start + timedelta(minutes=1))
                result["status"] = "partial" if result["skipped"] else "ok"
        except Busy:
            result["status"] = "busy"
        except Exception as exc:  # noqa: BLE001 - keep the next scheduled check alive
            logging.getLogger(__name__).error(
                "automatic detection failed: %s", type(exc).__name__
            )
            result["status"] = "error"
        self.last = result
        return result

    def stats(self):
        return {
            "interval": self.interval,
            "running": bool(self.thread and self.thread.is_alive()),
            "last": self.last,
        }
