import sqlite3
from concurrent.futures import Future
from contextlib import closing, contextmanager
from queue import Full, Queue
from threading import Lock, Thread
from time import sleep

from . import config as cfg
from .rollup import migrate
from .visitors import Regions

SCHEMA = """
BEGIN;
CREATE TABLE IF NOT EXISTS sources(
 id INTEGER PRIMARY KEY, dataset_id TEXT NOT NULL, source_key TEXT NOT NULL,
 generation INTEGER NOT NULL, file_id TEXT NOT NULL, format TEXT NOT NULL,
 timezone TEXT, bytes_kind TEXT, next_offset INTEGER NOT NULL DEFAULT 0,
 last_check TEXT, imported INTEGER DEFAULT 0, skipped INTEGER DEFAULT 0,
 errors INTEGER DEFAULT 0, state TEXT DEFAULT 'pending', updated_at TEXT,
 UNIQUE(dataset_id,source_key,generation));
CREATE TABLE IF NOT EXISTS logs(
 id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES sources(id),
 start_offset INTEGER NOT NULL, timestamp INTEGER NOT NULL, client_ip TEXT NOT NULL,
 request_method TEXT NOT NULL, request_uri TEXT NOT NULL, normalized_path TEXT NOT NULL,
 status_code INTEGER NOT NULL, response_time_ms REAL, bytes_sent INTEGER, user_agent TEXT,
 rule_hits TEXT, rule_version TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(source_id,start_offset));
CREATE INDEX IF NOT EXISTS time_idx ON logs(timestamp,id);
CREATE TABLE IF NOT EXISTS anomaly_alerts(
 id INTEGER PRIMARY KEY, dataset_id TEXT NOT NULL, alert_key TEXT NOT NULL,
 alert_type TEXT, severity TEXT, event_time INTEGER, detected_at TEXT DEFAULT CURRENT_TIMESTAMP,
 details TEXT, status TEXT DEFAULT 'open', resolved_at TEXT,
 UNIQUE(dataset_id,alert_key));
CREATE INDEX IF NOT EXISTS alert_idx ON anomaly_alerts(event_time,id);
CREATE TABLE IF NOT EXISTS audit(
 id INTEGER PRIMARY KEY, dataset_id TEXT NOT NULL, username TEXT NOT NULL,
 action TEXT NOT NULL, status INTEGER NOT NULL, at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS retention(
 source_id INTEGER PRIMARY KEY REFERENCES sources(id), removed INTEGER NOT NULL DEFAULT 0);
"""
INSERT = """INSERT INTO logs(source_id,start_offset,timestamp,client_ip,request_method,request_uri,
 normalized_path,status_code,response_time_ms,bytes_sent,user_agent,rule_hits,rule_version,
 browser,os_family,device,referrer,region,visitor,is_page)
 VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(source_id,start_offset) DO NOTHING"""


class Busy(Exception):
    pass


class Database:
    def __init__(self, settings):
        self.settings = settings
        self.regions = Regions(settings.regions_file) if settings.regions_file else None
        self.dataset = settings.dataset
        self.path = settings.db
        self.path.parent.mkdir(exist_ok=True, parents=True)
        self.version = 0
        self.tasks = Queue(cfg.WRITE_QUEUE_SIZE)
        self.importing = Lock()
        self.heavy = Lock()
        with closing(self.connect()) as c:
            if c.execute("pragma journal_mode=WAL").fetchone()[0] != "wal":
                raise RuntimeError("WAL 不可用")
            migrate(c, SCHEMA)
            self.visitor_key = c.execute(
                "select value from metadata where key='visitor_key'"
            ).fetchone()[0]
        self.worker = Thread(target=self._write_loop, name="sqlite-writer", daemon=True)
        self.worker.start()

    def connect(self):
        c = sqlite3.connect(self.path, timeout=cfg.BUSY_TIMEOUT_MS / 1000)
        c.row_factory = sqlite3.Row
        c.execute("pragma foreign_keys=ON")
        c.execute("pragma temp_store=FILE")
        return c

    @contextmanager
    def read(self):
        with closing(self.connect()) as c:
            c.execute("pragma query_only=on")
            c.execute("begin")
            yield c

    def _write_loop(self):
        with closing(self.connect()) as c:
            while (task := self.tasks.get()) is not None:
                fn, result = task
                try:
                    for attempt in range(2):
                        try:
                            with c:
                                c.execute("begin immediate")
                                data = fn(c)
                            break
                        except sqlite3.OperationalError as exc:
                            if getattr(exc, "sqlite_errorcode", None) not in (5, 6):
                                raise
                            if attempt:
                                raise Busy from exc
                            sleep(0.05)
                    self.version += 1
                    result.set_result(data)
                except Exception as exc:  # noqa: BLE001 - propagate all job failures to the submitting thread
                    result.set_exception(exc)

    def write(self, fn, wait=False):
        result = Future()
        try:
            self.tasks.put((fn, result), timeout=None if wait else 1)
        except Full:
            raise Busy from None
        return result.result()

    def close(self):
        self.tasks.put(None)
        self.worker.join()

    def source(self, key):
        with self.read() as c:
            row = c.execute(
                "select * from sources where dataset_id=? and source_key=? order by generation desc limit 1",
                (self.dataset, key),
            ).fetchone()
            return dict(row) if row else None

    def create_source(self, key, file_id, gen, fmt, zone):
        def create(c):
            c.execute(
                """insert into sources(dataset_id,source_key,generation,file_id,format,timezone,bytes_kind)
            values(?,?,?,?,?,?,?) on conflict do nothing""",
                (
                    self.dataset,
                    key,
                    gen,
                    file_id,
                    fmt,
                    str(zone or "log"),
                    "reported" if fmt == "csv" else "body",
                ),
            )

        self.write(create, True)
        return self.source(key)

    def commit_batch(self, source, batch, digest, fmt):
        rows, end, skipped, errors = batch

        def commit(c):
            kind = "reported" if fmt == "csv" else "body"
            if fmt.startswith("custom:"):
                pattern = c.execute(
                    "select pattern from formats where dataset=? and id=?",
                    (self.dataset, fmt[7:]),
                ).fetchone()[0]
                if "$bytes_sent" in pattern and "$body_bytes_sent" not in pattern:
                    kind = "reported"
            n = c.executemany(INSERT, ((source["id"], *r) for r in rows)).rowcount
            changed = c.execute(
                """update sources set next_offset=?,last_check=?,format=?,bytes_kind=?,imported=imported+?,
            skipped=skipped+?,errors=errors+?,state='active',updated_at=current_timestamp
            where id=? and dataset_id=? and next_offset=?""",
                (
                    end,
                    digest,
                    fmt,
                    kind,
                    n,
                    skipped + len(rows) - n,
                    errors,
                    source["id"],
                    self.dataset,
                    source["next_offset"],
                ),
            )
            if changed.rowcount != 1:
                raise Busy()
            return n

        n = self.write(commit, True)
        source.update(
            next_offset=end,
            last_check=digest,
            format=fmt,
            imported=source["imported"] + n,
            errors=source["errors"] + errors,
            skipped=source["skipped"] + skipped + len(rows) - n,
        )
        return n

    def state(self, source_id, state):
        self.write(
            lambda c: (
                c.execute(
                    "update sources set state=?,updated_at=current_timestamp where id=? and dataset_id=?",
                    (state, source_id, self.dataset),
                ).rowcount
            )
        )
