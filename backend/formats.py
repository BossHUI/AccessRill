"""Parse a delimited subset of Nginx log_format without running user regexes."""

import re
import shlex
from datetime import datetime

MONTHS = [
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
]


def local_time(date):
    day, mon, tail = date.split("/")
    return datetime.strptime(
        f"{day}/{MONTHS.index(mon) + 1}/{tail}", "%d/%m/%Y:%H:%M:%S %z"
    )


class Template:
    def __init__(self, source):
        pattern = source.strip()
        if pattern.startswith("log_format "):
            tokens = shlex.split(pattern.removesuffix(";"))
            pattern = "".join(tokens[2:])
        pieces = re.split(r"\$([A-Za-z_][A-Za-z0-9_]*)", pattern)
        self.prefix = pieces[0]
        self.parts = list(zip(pieces[1::2], pieces[2::2]))
        keys = set(pieces[1::2])
        if (
            not (1 <= len(self.parts) <= 48)
            or any(not s for _, s in self.parts[:-1])
            or len(keys) != len(self.parts)
        ):
            raise ValueError("模板最多 48 个变量，相邻变量需分隔且不能重复")
        if (
            not {"remote_addr", "status"} <= keys
            or not keys & {"time_local", "time_iso8601"}
            or not (
                "request" in keys
                or ("request_method" in keys and keys & {"uri", "request_uri"})
            )
        ):
            raise ValueError("需要客户端 IP、时间、请求和状态码变量")

    def __call__(self, line):
        if not line.startswith(self.prefix):
            raise ValueError
        pos = len(self.prefix)
        fields = {}
        for key, sep in self.parts:
            end = line.find(sep, pos) if sep else len(line)
            if end < 0:
                raise ValueError
            fields[key] = line[pos:end]
            pos = end + len(sep)
        if pos != len(line):
            raise ValueError
        if "request" in fields:
            method, uri, _ = fields["request"].split(" ", 2)
        else:
            method = fields["request_method"]
            uri = fields.get("request_uri", fields.get("uri"))
        date = fields.get("time_iso8601")
        if not date:
            date = local_time(fields["time_local"]).isoformat()
        return {
            "remote_addr": fields["remote_addr"],
            "time_iso8601": date,
            "request_method": method,
            "request_uri": uri,
            "status": fields["status"],
            "body_bytes_sent": fields.get(
                "body_bytes_sent", fields.get("bytes_sent", "-")
            ),
            "request_time": fields.get("request_time"),
            "http_referer": fields.get("http_referer"),
            "http_user_agent": fields.get("http_user_agent"),
        }


def load_template(db, fmt):
    if not fmt.startswith("custom:"):
        return None
    with db.read() as c:
        row = c.execute(
            "select pattern from formats where dataset=? and id=?",
            (db.dataset, fmt[7:]),
        ).fetchone()
        if not row:
            raise ValueError("模板不存在")
        return Template(row[0])
