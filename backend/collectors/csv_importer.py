from datetime import UTC
from hashlib import file_digest, sha256
from time import monotonic

from ..database import Busy
from ..log_parser import LogParser
from ..models import ImportResult


def checkpoint(f, pos):
    saved = f.tell()
    try:
        f.seek(max(0, pos - 256))
        return sha256(f.read(min(256, pos))).hexdigest()
    finally:
        f.seek(saved)


class CSVImporter:
    def __init__(self, db):
        self.db = db

    def import_file(self, f, zone=None, fmt="auto"):
        if not self.db.importing.acquire(False):
            raise Busy()
        try:
            return self._import(f, zone, fmt)
        finally:
            self.db.importing.release()

    def _import(self, f, zone, fmt):
        t = monotonic()
        f.seek(0)
        first = f.readline(65537).decode("utf-8-sig", errors="replace").rstrip("\r\n")
        if not first:
            raise ValueError("请提供非空的日志文件")
        parser = LogParser(fmt, db=self.db)
        parser.identify(first)
        if fmt == "combined_time" or parser.template:
            try:
                parser.parse(first)
            except (ValueError, OverflowError, OSError):
                raise ValueError("首行不符合指定日志格式") from None
        f.seek(0)
        key = ("csv:" if parser.fmt == "csv" else "file:") + file_digest(
            f, "sha256"
        ).hexdigest()
        zone = (
            zone
            or self.db.settings.zone
            or (UTC if self.db.dataset == "demo" else None)
        )
        f.seek(0)
        source = self.db.source(key)
        if not source:
            source = self.db.create_source(key, key, 0, parser.fmt, zone)
        if source["format"] != parser.fmt:
            raise ValueError("文件格式与首次导入不一致")
        if not source["next_offset"] and str(zone or "log") != source["timezone"]:
            self.db.write(
                lambda c: (
                    c.execute(
                        "update sources set timezone=? where id=? and next_offset=0",
                        (str(zone or "log"), source["id"]),
                    ).rowcount
                )
            )
        duplicate = source["state"] == "complete"
        initial = source["imported"]
        if not duplicate:
            if source["next_offset"] and str(zone or "log") != source["timezone"]:
                raise ValueError("续传时区与首次导入不符")
            f.seek(0)
            parser.zone = zone
            try:
                for batch in parser.iter_batches(f, source["next_offset"]):
                    self.db.commit_batch(
                        source, batch, checkpoint(f, batch[1]), parser.fmt
                    )
                if not source["imported"] and source["errors"]:
                    raise ValueError("没有有效记录，请检查格式")
                self.db.state(source["id"], "complete")
            except Exception as exc:
                exc.progress = {
                    k: source[k]
                    for k in ("id", "next_offset", "imported", "errors", "skipped")
                }
                self.db.state(source["id"], "interrupted")
                raise
        return ImportResult(
            source_id=source["id"],
            imported=source["imported"] - initial,
            skipped=source["skipped"],
            errors=source["errors"],
            next_offset=source["next_offset"],
            state="duplicate" if duplicate else "complete",
            duration_seconds=round(monotonic() - t, 3),
        )
