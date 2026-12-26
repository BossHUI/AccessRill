from datetime import UTC, datetime
from ipaddress import ip_network

from .. import config as cfg
from ..log_parser import mask
from ..models import Overview
from ..rollup import scope

UNITS = {"minute": 60000, "hour": 3600000, "day": 86400000}


def iso(t):
    return (
        datetime.fromtimestamp(t / 1000, UTC).isoformat().replace("+00:00", "Z")
        if t is not None
        else None
    )


def pct(n, total):
    return n * 100 / total if total else None


def network(ip):
    return str(ip_network(ip + ("/48" if ":" in ip else "/24"), strict=False))


class StatsService:
    def __init__(self, c, db, q):
        self.db = db
        self.c, self.dataset, self.q = c, db.dataset, q
        self.unit = UNITS[q.granularity]
        self.offset = (
            int(db.settings.zone.utcoffset(None).total_seconds() * 1000)
            if db.settings.zone
            else 0
        )
        self.base, self.values = scope(c, db, q.source_id)
        self.scope_key = self.values[1] if q.source_id is not None else ""

        # Use index ends rather than scanning every row to discover default bounds.
        def endpoint(order):
            row = c.execute(
                "select timestamp from logs indexed by time_idx where "
                + self.base
                + " order by timestamp "
                + order
                + " limit 1",
                self.values,
            ).fetchone()
            return row[0] if row else None

        lo, hi = endpoint("asc"), endpoint("desc")
        self.latest = hi
        hi = hi or 0
        self.start = (lo or 0) // 1000 * 1000
        self.end = (hi // 1000 + 1) * 1000
        if q.scope == "day" and not (q.start_time or q.end_time):
            self.start = (hi + self.offset) // UNITS["day"] * UNITS["day"] - self.offset
            self.end = self.start + UNITS["day"]
        if q.start_time:
            self.start = round(q.start_time.timestamp() * 1000)
        if q.end_time:
            self.end = round(q.end_time.timestamp() * 1000)
        if self.end <= self.start:
            if not q.end_time:
                self.end = self.start + 1000
            elif not q.start_time:
                self.start = self.end - 1000
            else:
                raise ValueError("时间范围无效")
        self.where = self.base + " and timestamp>=? and timestamp<?"
        self.params = (*self.values, self.start, self.end)
        kinds = c.execute(
            "select count(distinct bytes_kind) from sources where dataset_id=?",
            (self.dataset,),
        ).fetchone()[0]
        self.mixed = (
            kinds > 1
            and c.execute(
                f"""select count(distinct bytes_kind)>1 from sources where id in
            (select distinct source_id from logs where {self.where})""",
                self.params,
            ).fetchone()[0]
        )
        self.range = {
            "start": iso(self.start),
            "end": iso(self.end),
            "latest": iso(self.latest),
            "dataset": self.dataset,
            "offset_minutes": self.offset // 60000,
        }

    def rows(self, fields, suffix="", more=()):
        return self.c.execute(
            f"select {fields} from logs where {self.where} {suffix}",
            (*self.params, *more),
        )

    def get_traffic_overview(self):
        d = dict(
            self.rows("""count(*) total_requests,count(distinct client_ip) unique_ips,
               avg(response_time_ms) avg_response_time,count(response_time_ms) valid_count,
               sum(bytes_sent) total_bytes,count(bytes_sent) byte_count,
               count(case when status_code>=400 then 1 end) error_count,
               count(case when status_code>=500 then 1 end) server_errors""").fetchone()
        )
        n = d["total_requests"]
        if self.mixed:
            d["total_bytes"] = None
        d["mixed_byte_units"] = bool(self.mixed)
        d.update(
            time_range=self.range,
            avg_qps=n * 1000 / (self.end - self.start) if n else None,
            peak_qps=self.peak("count(*)"),
            error_rate=pct(d["error_count"], n),
        )
        return Overview(**d).model_dump()

    def peak(self, expr):
        row = self.rows(
            expr + " peak", "group by timestamp/1000 order by peak desc limit 1"
        ).fetchone()
        return row[0] if row else None

    def bucket(self, unit):
        return f"(timestamp+({self.offset}))/{unit}*{unit}-({self.offset})"

    def series(self, unit=None):
        unit = unit or self.unit
        bucket = self.bucket(unit)
        rows = self.rows(
            bucket
            + """ t,count(*) count,count(distinct client_ip) ips,sum(bytes_sent) bytes, avg(response_time_ms) avg_ms,
          sum(status_code between 400 and 499) client_errors,sum(status_code>=500) server_errors""",
            "group by t order by t limit ?",
            (cfg.MAX_CHART_POINTS + 1,),
        )
        points = []
        for r in rows:
            if len(points) >= cfg.MAX_CHART_POINTS:
                raise ValueError("时间点过多，请改用更粗的粒度或缩小范围")
            d = dict(r)
            if self.mixed:
                d["bytes"] = None
            d["time"] = iso(d.pop("t"))
            d["error_rate"] = pct(d["client_errors"] + d["server_errors"], d["count"])
            d["rate_5xx"] = pct(d["server_errors"], d["count"])
            d["rate_4xx"] = pct(d["client_errors"], d["count"])
            points.append(d)
        return points

    def get_time_distribution(self):
        p = self.series()
        peak = max(p, key=lambda x: x["count"], default={})
        return {
            "distribution": p,
            "granularity": self.q.granularity,
            "peak_count": peak.get("count"),
            "peak_time": peak.get("time"),
        }

    def get_top_urls(self, limit=20, order="count"):
        order = {
            "count": "count",
            "avg": "avg_response_time",
            "bytes": "bytes",
            "error": "error_rate",
            "5xx": "server_errors",
            "rate_5xx": "rate_5xx",
        }[order]
        items = [
            dict(r)
            for r in self.rows(
                """normalized_path url,count(*) count,
        avg(response_time_ms) avg_response_time,count(response_time_ms) valid_count,
        sum(bytes_sent) bytes,100.0*avg(status_code>=400) error_rate,
        sum(status_code between 400 and 499) client_errors,
        100.0*avg(status_code between 400 and 499) rate_4xx,
        sum(status_code>=500) server_errors,100.0*avg(status_code>=500) rate_5xx""",
                f"group by normalized_path order by {order} desc,url limit ?",
                (limit,),
            )
        ]
        if self.mixed:
            for item in items:
                item["bytes"] = None
        return {"total": len(items), "urls": items}

    def get_top_ips(self, limit=20, *, include_methods=True):
        ranked = self.rows(
            "client_ip,count(*) n",
            "group by client_ip order by n desc,client_ip limit ?",
            (limit,),
        )
        ips = {ip: {"ip": mask(ip), "count": n, "methods": {}} for ip, n in ranked}
        if ips and include_methods:
            placeholders = ",".join("?" for _ in ips)
            for ip, m, n in self.rows(
                "client_ip,request_method,count(*)",
                f"and client_ip in ({placeholders}) group by client_ip,request_method",
                tuple(ips),
            ):
                ips[ip]["methods"][m] = n
        return {"total": len(ips), "ips": list(ips.values())}

    def breakdown(self, expr, key):
        cap = 500 if key == "code" else 100
        rows = list(
            self.rows(
                expr + " label,count(*) n",
                "group by label order by n desc,label limit ?",
                (cap,),
            )
        )
        total = self.rows("count(*)").fetchone()[0]
        return [
            {key: label, "count": n, "percentage": pct(n, total)} for label, n in rows
        ]

    def methods(self):
        return {"methods": self.breakdown("request_method", "method")}

    def sources(self):
        self.c.create_function("subnet", 1, network, deterministic=True)
        return {"networks": self.breakdown("subnet(client_ip)", "network")}

    def codes(self):
        dist = self.breakdown("status_code", "code")
        for item in dist:
            item["category"] = str(item["code"] // 100) + "xx"
        cats = self.breakdown("cast(status_code/100 as text)||'xx'", "category")
        return {
            "total": sum(x["count"] for x in cats),
            "distribution": dist,
            "category_summary": cats,
        }
