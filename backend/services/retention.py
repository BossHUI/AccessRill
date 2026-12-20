"""Small retention jobs share the application's single writer."""

import threading
from collections import Counter
from datetime import UTC, datetime, timedelta

from .stats import iso

TABLES = {
    "details": (
        "logs",
        "timestamp",
        "source_id in (select id from sources where dataset_id=?)",
    ),
    "alerts": ("anomaly_alerts", "event_time", "dataset_id=?"),
    "summaries": (
        "minutes",
        "minute",
        "source_id in (select id from sources where dataset_id=?)",
    ),
}


def delete_batch(c, kind, dataset, cutoff):
    table, stamp, scope = TABLES[kind]
    sql = f"from {table} where {scope} and {stamp}<? order by {stamp} limit 500"
    if kind == "summaries":
        return c.execute(
            f"delete from minutes where (source_id,minute) in (select source_id,minute {sql})",
            (dataset, cutoff),
        ).rowcount
    statement = f"delete from {table} where id in (select id {sql})"
    if kind == "alerts":
        return c.execute(statement, (dataset, cutoff)).rowcount
    removed = c.execute(
        statement + " returning source_id", (dataset, cutoff)
    ).fetchall()
    c.executemany(
        """insert into retention(source_id,removed) values(?,?)
        on conflict(source_id) do update set removed=removed+excluded.removed""",
        Counter(r[0] for r in removed).items(),
    )
    return len(removed)


class Retention:
    def __init__(self, db):
        self.db = db
        self.days = db.settings.detail_days
        self.summary = db.settings.summary_days
        self.enabled = bool(db.dataset == "live" and self.days)
        self.done = threading.Event()
        self.thread = None
        self.last = None

    def start(self):
        if self.enabled:
            self.thread = threading.Thread(
                target=self.run, daemon=True, name="log-retention"
            )
            self.thread.start()

    def stop(self):
        self.done.set()
        if self.thread:
            self.thread.join()

    def stats(self):
        return {
            "enabled": self.enabled,
            "detail_days": self.days,
            "summary_days": self.summary,
            "last": self.last,
        }

    def run(self):
        while not self.done.is_set():
            result = self.check()
            self.done.wait(
                60 if result.get("error") else 2 if result.get("pending") else 3600
            )

    def check(self, now=None):
        if not self.enabled:
            return None
        now = now or datetime.now(UTC)
        limit = int((now - timedelta(days=self.days)).timestamp() * 1000)
        ranges = {"details": limit, "alerts": limit}
        if self.summary:
            ranges["summaries"] = int(
                (now - timedelta(days=self.summary)).timestamp() // 60
            )
        result = {
            "time": now.isoformat(),
            "removed": {},
            "pending": False,
            "oldest": None,
            "error": None,
        }
        oldest = []
        try:
            for kind, cutoff in ranges.items():
                if self.done.is_set():
                    break
                table, stamp, scope = TABLES[kind]

                def first(stamp=stamp, table=table, scope=scope, cutoff=cutoff):
                    with self.db.read() as c:
                        row = c.execute(
                            f"select {stamp} from {table} where {scope} and {stamp}<? order by {stamp} limit 1",
                            ("live", cutoff),
                        ).fetchone()
                        return row[0] if row else None

                if first() is None:
                    continue
                result["removed"][kind] = self.db.write(
                    lambda c, k=kind, t=cutoff: delete_batch(c, k, "live", t)
                )
                remaining = first()
                if remaining is not None:
                    oldest.append(remaining * (60000 if kind == "summaries" else 1))
            result["pending"] = bool(oldest)
            result["oldest"] = iso(min(oldest)) if oldest else None
        except Exception as exc:  # noqa: BLE001 - retry transient failures without stopping the service
            result["error"] = type(exc).__name__
        self.last = result
        return result
