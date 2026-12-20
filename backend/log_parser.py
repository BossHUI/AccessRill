import csv
import json
import logging
import math
import re
from datetime import datetime
from ipaddress import ip_address
from urllib.parse import unquote

from . import config as cfg
from .formats import load_template, local_time
from .visitors import classify

COLUMNS = [
    "timestamp",
    "client_ip",
    "request_method",
    "request_uri",
    "status_code",
    "response_time_ms",
    "bytes_sent",
]
RULES = {k: [re.compile(s) for s in rules] for k, rules in cfg.ATTACK_PATTERNS.items()}
NGINX = re.compile(
    r'(\S+) \S+ \S+ \[([^\]]+)\] "([A-Z]+) ([^"]+) HTTP/[\d.]+" (\d{3}) (\d+|-)(?: "([^"]*)" "([^"]*)")?(?: ([\d.]+))?'
)


def mask(ip):
    obj = ip_address(ip)
    if obj.version == 4:
        return ip.rsplit(".", 1)[0] + ".*"
    return ":".join(obj.exploded.split(":")[:3]) + ":*"


def safe_path(uri):
    path = unquote(uri).split("?", 1)[0].split("#", 1)[0]
    if not path.startswith("/"):
        return "/[hidden]"
    path = re.sub(
        r"(?i)(/|;)(token|key|pass(?:word)?|secret|session|auth)[=/][^/;]*",
        r"\1\2/[hidden]",
        path,
    )
    path = re.sub(r"(?i)/[A-Za-z0-9_.=-]{32,}", "/[hidden]", path)
    return re.sub(r"[\x00-\x1f]", "", path)[:512]


class LogParser:
    def __init__(self, fmt="auto", zone=None, db=None):
        self.db = db
        self.template = load_template(db, fmt)
        self.fmt, self.zone = fmt, zone

    def identify(self, line):
        if self.template:
            return False
        if line.startswith("timestamp,"):
            if self.fmt not in ("auto", "csv"):
                raise ValueError("文件格式不匹配")
            try:
                fields = next(csv.reader([line]))
            except csv.Error:
                raise ValueError("CSV 表头不匹配") from None
            if fields[:7] != COLUMNS or fields[7:] not in ([], ["user_agent"]):
                raise ValueError("CSV 表头不匹配")
            self.fmt = "csv"
            return True
        if self.fmt == "auto":
            if line.lstrip().startswith("{"):
                self.fmt = "json"
                return False
            match = NGINX.fullmatch(line)
            if not match or match[9]:
                raise ValueError("无法判断格式，请配置日志格式")
            self.fmt = "combined" if match[7] is not None else "common"
        return False

    def parse(self, line):
        ref = None
        if self.fmt == "csv":
            date, ip, method, uri, status, ms, size, *rest = next(
                csv.reader([line], strict=True)
            )
            if len(rest) > 1:
                raise ValueError
            ua = rest[0] if rest else None
            dt = datetime.fromisoformat(date)
            if dt.tzinfo is None:
                if self.zone is None:
                    raise MissingZone("无偏移的 CSV 必须指定时区")
                dt = dt.replace(tzinfo=self.zone)
        elif self.fmt == "json" or self.template:
            try:
                obj = self.template(line) if self.template else json.loads(line)
                date, ip, method, uri, status, size = (
                    obj[k]
                    for k in (
                        "time_iso8601",
                        "remote_addr",
                        "request_method",
                        "request_uri",
                        "status",
                        "body_bytes_sent",
                    )
                )
                dt = datetime.fromisoformat(date)
                ua = obj.get("http_user_agent")
                ref = obj.get("http_referer")
                seconds = obj.get("request_time")
                if (
                    dt.tzinfo is None
                    or not all(isinstance(v, str) for v in (ip, method, uri))
                    or (ua is not None and not isinstance(ua, str))
                ):
                    raise ValueError
                if (
                    type(status) not in (str, int)
                    or type(size) not in (str, int)
                    or isinstance(seconds, bool)
                ):
                    raise ValueError
                uri.encode("utf-8")
                ms = None if seconds in ("-", None, "") else float(seconds) * 1000
            except (KeyError, TypeError, RecursionError):
                raise ValueError from None
        else:
            m = NGINX.fullmatch(line)
            if not m:
                raise ValueError
            ip, date, method, uri, status, size, ref, ua, seconds = m.groups()
            if (ua is not None) != (self.fmt != "common") or (seconds is not None) != (
                self.fmt == "combined_time"
            ):
                raise ValueError
            dt = local_time(date)
            ms = float(seconds) * 1000 if seconds else None
        ms = None if ms in ("", "-", None) else float(ms)
        size = None if size in ("", "-") else int(size)
        status = int(status)
        if not (100 <= status <= 599 and uri and re.fullmatch("[A-Z]{1,24}", method)):
            raise ValueError
        if ms is not None and (not math.isfinite(ms) or ms < 0):
            raise ValueError
        if size is not None and not 0 <= size < 2**63:
            raise ValueError
        ip = str(ip_address(ip))
        hits = ",".join(
            k for k, rules in RULES.items() if any(r.search(uri) for r in rules)
        )
        path = safe_path(uri)
        norm = re.sub(r"^/api/notes/[0-9]+$", "/api/notes/{id}", path)
        # Only persist the matched client family, never a raw UA containing secrets.
        family = next(
            (s for s in reversed(cfg.CRAWLER_UAS) if s in (ua or "").lower()), None
        )
        return (
            round(dt.timestamp() * 1000),
            ip,
            method,
            path,
            norm,
            status,
            ms,
            size,
            family or ("other" if ua else None),
            hits,
            cfg.RULE_VERSION,
            *classify(
                ip,
                ua,
                ref,
                family,
                self.db.visitor_key if self.db else None,
                self.db.regions if self.db else None,
                method,
                path,
                status,
            ),
        )

    def iter_batches(self, f, offset=0, follow=False, stop=lambda: False):
        """Each yielded position is immediately after the last complete record."""
        f.seek(offset)
        rows = []
        start = end = offset
        errors = skipped = count = 0
        while not stop():
            pos = f.tell()
            raw = f.readline(cfg.MAX_LINE_BYTES + 1)
            if not raw:
                break
            huge = len(raw) > cfg.MAX_LINE_BYTES
            while huge and raw and not raw.endswith(b"\n"):
                if stop():
                    return
                raw = f.readline(cfg.MAX_LINE_BYTES)
            if follow and not raw.endswith(b"\n"):
                break
            if count and f.tell() - start > cfg.MAX_BATCH_BYTES:
                yield rows, end, skipped, errors
                start = end
                rows = []
                errors = skipped = count = 0
            end = f.tell()
            count += 1
            try:
                if huge:
                    raise ValueError
                line = raw.decode("utf-8-sig").rstrip("\r\n")
                if not line:
                    skipped += 1
                elif (pos == 0 or self.fmt == "auto") and self.identify(line):
                    pass
                else:
                    rows.append((pos, *self.parse(line)))
            except MissingZone:
                raise
            except (ValueError, OverflowError, OSError, csv.Error) as exc:
                if self.fmt == "auto" or (pos == 0 and self.fmt == "csv"):
                    raise ValueError("请检查首行、编码和日志格式") from None
                if not errors:
                    logging.getLogger(__name__).warning(
                        "invalid %s record at byte %d (%s)",
                        self.fmt,
                        pos,
                        type(exc).__name__,
                    )
                errors += 1
            # Header bytes advance the checkpoint but do not consume a data slot.
            if (
                len(rows) + errors + skipped >= cfg.BATCH_SIZE
                or end - start >= cfg.MAX_BATCH_BYTES
            ):
                yield rows, end, skipped, errors
                start = end
                rows = []
                count = errors = skipped = 0
        if count:
            yield rows, end, skipped, errors


class MissingZone(ValueError):
    pass
