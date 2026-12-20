import os
import re
import threading
from hashlib import sha256
from time import monotonic

from .. import config as cfg
from ..formats import load_template
from ..log_parser import LogParser
from .csv_importer import checkpoint


def identity(stat):
    return f"{stat.st_dev}:{stat.st_ino}"


def open_live(path):
    if os.name != "nt":
        return path.open("rb")
    # Permit logrotate/rename while retaining the old handle for a final drain.
    import ctypes
    import msvcrt
    from ctypes import wintypes

    create = ctypes.WinDLL("kernel32", use_last_error=True).CreateFileW
    create.restype = wintypes.HANDLE
    create.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    handle = create(str(path), 0x80000000, 7, None, 3, 128, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), "rb")


class FileWatcher:
    def __init__(self, db, target=None):
        self.db = db
        self.path = target.path if target else db.settings.watch
        self.name = target.name if target else "主日志"
        self.fmt = target.fmt if target else db.settings.fmt
        self.key = "tail:" + sha256(str(self.path).encode()).hexdigest()
        self.done = threading.Event()
        self.thread = None
        self.f = None
        self.source = None
        self.signature = None
        self.error = None
        self.gap = False
        self.pending = 0
        self.delay = 0
        self.retry_at = 0
        self.paused = False
        self.managed = False

    def start(self):
        if self.path and not self.is_running():
            self.done.clear()
            self.thread = threading.Thread(
                target=self.run, name="nginx-tail", daemon=True
            )
            self.thread.start()

    def is_running(self):
        return bool(self.thread and self.thread.is_alive())

    def stop(self):
        self.done.set()
        if self.thread:
            self.thread.join()
        if self.f:
            self.f.close()
            self.f = None
        self.signature = None

    def run(self):
        delay = cfg.WATCH_INTERVAL
        while not self.done.is_set():
            try:
                self.poll()
                delay = cfg.WATCH_INTERVAL
                self.error = None
            except Exception as exc:  # noqa: BLE001 - isolate each poll and report its failure in status
                self.error = type(exc).__name__
                delay = min(60, delay * 2)
                if self.f:
                    self.f.close()
                    self.f = None
                self.signature = None
            self.done.wait(delay)

    def poll(self, budget=None):
        stat = self.path.stat()
        if self.managed and not allowed(self.db.settings.log_root, self.path):
            raise ValueError("来源路径不可用")
        signature = identity(stat), stat.st_size, stat.st_mtime_ns
        if self.signature == signature:
            return
        if self.f and identity(stat) != self.source["file_id"]:
            if not self.drain(budget):
                return
            if os.fstat(self.f.fileno()).st_size != self.source["next_offset"]:
                self.gap = True
            self.f.close()
            self.f = None
        if not self.f:
            self.f = open_live(self.path)
            self.source = self.db.source(self.key)
        stat = os.fstat(self.f.fileno())
        s = self.source
        if (
            not s
            or identity(stat) != s["file_id"]
            or stat.st_size < s["next_offset"]
            or (
                s["next_offset"]
                and checkpoint(self.f, s["next_offset"]) != s["last_check"]
            )
        ):
            if s:
                self.gap = True
                self.db.state(s["id"], "rotated")
            self.source = self.db.create_source(
                self.key,
                identity(stat),
                s["generation"] + 1 if s else 0,
                self.fmt,
                self.db.settings.zone,
            )
        self.signature = signature if self.drain(budget) else None

    def drain(self, budget=None):
        s = self.source
        parser = LogParser(
            s["format"] if s["next_offset"] else self.fmt,
            self.db.settings.zone,
            self.db,
        )
        for batch in parser.iter_batches(
            self.f, s["next_offset"], True, self.done.is_set
        ):
            if batch[3] >= 3 and not batch[0]:
                raise ValueError("格式变化，采集暂停")
            self.db.commit_batch(s, batch, checkpoint(self.f, batch[1]), parser.fmt)
            if budget is not None:
                budget -= 1
                if not budget:
                    self.pending = max(
                        0, os.fstat(self.f.fileno()).st_size - s["next_offset"]
                    )
                    return False
        self.pending = max(0, os.fstat(self.f.fileno()).st_size - s["next_offset"])
        return True

    def get_stats(self):
        return {
            "running": self.is_running(),
            "pending_bytes": self.pending,
            "error": self.error,
            "possible_gap": self.gap,
            "paused": self.paused,
            "source": self.key[5:],
            "offset": self.source["next_offset"] if self.source else 0,
            "errors": self.source["errors"] if self.source else 0,
            "source_id": self.source["id"] if self.source else None,
        }


def allowed(root, path):
    return bool(
        root
        and path.parent == root
        and re.fullmatch(
            r"[\w .-]{1,128}\.(?:log|csv|jsonl|ndjson)", path.name, re.IGNORECASE
        )
        and not path.name.startswith(".")
        and not path.is_symlink()
        and path.resolve() == path
        and path.is_file()
        and path.stat().st_nlink == 1
    )


class WatchGroup:
    def __init__(self, db):
        self.db = db
        self.lock = threading.Lock()
        self.root = db.settings.log_root
        self.files = [FileWatcher(db, target) for target in db.settings.targets]
        self.done = threading.Event()
        self.thread = None
        for f in self.files:
            f.done = self.done
        with db.read() as c:
            saved = c.execute(
                "select * from watched where dataset=? order by rowid", (db.dataset,)
            ).fetchall()
        for row in saved:
            existing = next((f for f in self.files if f.key == row["key"]), None)
            if not existing and self.root and row["file"]:
                path = self.root / row["file"]
                existing = FileWatcher(db, cfg.Source(row["name"], path, row["fmt"]))
                if path.parent != self.root or row["key"] != existing.key:
                    continue
                existing.done = self.done
                existing.managed = True
                self.files.append(existing)
            if existing:
                existing.paused = bool(row["paused"])
                existing.source = db.source(existing.key)
        if len(self.files) > 8:
            raise ValueError("监听清单和 Web 来源合计不可超过 8 个")

    def choices(self):
        if not self.root:
            return []
        used = {f.path for f in self.files}
        return sorted(
            p.name
            for p in self.root.iterdir()
            if p not in used and allowed(self.root, p)
        )[:200]

    def add(self, name, file, fmt):
        with self.lock:
            if (
                len(self.files) >= 8
                or not name
                or any(f.name == name for f in self.files)
            ):
                raise ValueError("名称为空、已使用或来源已达 8 个")
            if not self.root or file not in self.choices():
                raise ValueError("请选择可用的日志文件")
            if fmt not in cfg.FORMATS and not load_template(self.db, fmt):
                raise ValueError("格式无效")
            f = FileWatcher(self.db, cfg.Source(name, self.root / file, fmt))
            f.done = self.done
            f.managed = True
            self.db.write(
                lambda c: (
                    c.execute(
                        "insert into watched(dataset,key,name,file,fmt) values(?,?,?,?,?) on conflict(dataset,key) do update set name=excluded.name,file=excluded.file,fmt=excluded.fmt,paused=0",
                        (self.db.dataset, f.key, name, file, fmt),
                    ).rowcount
                )
            )
            self.files.append(f)
            if not self.thread:
                self.start()
            return f.name

    def pause(self, key, paused):
        with self.lock:
            f = next((w for w in self.files if w.key == "tail:" + key), None)
            if not f:
                raise ValueError("来源不存在")
            self.db.write(
                lambda c: (
                    c.execute(
                        "insert into watched(dataset,key,paused) values(?,?,?) on conflict(dataset,key) do update set paused=excluded.paused",
                        (self.db.dataset, f.key, int(paused)),
                    ).rowcount
                )
            )
            f.paused = paused
            f.signature = f.error = None
            f.retry_at = f.delay = 0
            return f.paused

    def start(self):
        if self.files:
            self.thread = threading.Thread(
                target=self.run, name="nginx-sources", daemon=True
            )
            self.thread.start()

    def stop(self):
        self.done.set()
        if self.thread:
            self.thread.join()
        for f in self.files:
            f.stop()

    def run(self):
        while not self.done.is_set():
            self.poll(scheduled=True)
            self.done.wait(cfg.WATCH_INTERVAL)

    def poll(self, scheduled=False):
        for f in self.files:
            if self.done.is_set():
                return
            with self.lock:
                if f.paused or (scheduled and monotonic() < f.retry_at):
                    continue
                try:
                    f.poll(budget=4)
                    f.error = None
                    f.delay = f.retry_at = 0
                except Exception as exc:  # noqa: BLE001 - isolate a failed file
                    f.error = type(exc).__name__
                    f.delay = min(60, max(cfg.WATCH_INTERVAL, f.delay * 2))
                    f.retry_at = monotonic() + f.delay
                    if isinstance(exc, FileNotFoundError):
                        # A rename may precede recreation. Retain the old file for draining.
                        continue
                    if f.f:
                        f.f.close()
                        f.f = None
                    f.signature = None

    def get_stats(self):
        running = bool(self.thread and self.thread.is_alive())
        files = [dict(f.get_stats(), name=f.name, running=running) for f in self.files]
        return {
            "running": running,
            "files": files,
            "pending_bytes": sum(f.pending for f in self.files),
            "error": next((f.error for f in self.files if f.error), None),
            "possible_gap": any(f.gap for f in self.files),
            "source_id": files[0]["source_id"] if len(files) == 1 else None,
        }
