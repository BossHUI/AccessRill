from math import ceil
from statistics import pstdev

from .. import config as cfg
from .stats import pct


def quantile(xs, p):
    k = (len(xs) - 1) * p
    i = int(k)
    return xs[i] + (xs[ceil(k)] - xs[i]) * (k - i)


class PerformanceService:
    def __init__(self, stats):
        self.s = stats

    def latency(self):
        s = self.s
        total, n, avg, low, high = s.rows(
            "count(*),count(response_time_ms),avg(response_time_ms),min(response_time_ms),max(response_time_ms)"
        ).fetchone()
        reason = (
            "range_too_large"
            if n > cfg.MAX_PERCENTILE_ROWS
            else (None if n else "no_latency")
        )
        xs = (
            []
            if reason
            else sorted(
                row[0]
                for row in s.rows(
                    "response_time_ms",
                    "and response_time_ms is not null limit ?",
                    (cfg.MAX_PERCENTILE_ROWS + 1,),
                )
            )
        )
        data = {
            name: quantile(xs, p) if xs else None
            for name, p in zip(("median", "p90", "p95", "p99"), (0.5, 0.9, 0.95, 0.99))
        }
        return dict(
            **data,
            total_requests=total,
            reason=reason,
            avg=avg,
            min=low,
            max=high,
            std=pstdev(xs) if xs else None,
            valid_count=n,
            coverage=n / total if total else None,
        )

    def response(self):
        s = self.s
        data = self.latency()
        n = data["valid_count"]
        bins = [0] * 5
        for i, count in s.rows(
            """case when response_time_ms<50 then 0 when response_time_ms<100 then 1
           when response_time_ms<500 then 2 when response_time_ms<=1000 then 3 else 4 end bucket,count(*)""",
            "and response_time_ms is not null group by bucket",
        ):
            bins[i] = count
        dist = [
            {"range": title, "count": value, "percentage": pct(value, n)}
            for title, value in zip(
                ["<50", "50–<100", "100–<500", "500–1000", ">1000"], bins
            )
        ]
        return dict(
            **data,
            distribution=dist,
            slow_uris=[
                r
                for r in s.get_top_urls(10, "avg")["urls"]
                if r["avg_response_time"] is not None
            ],
        )

    def errors(self, trend=None):
        n, bad, server = self.s.rows(
            "count(*),sum(status_code>=400),sum(status_code>=500)"
        ).fetchone()
        return {
            "overall_error_rate": pct(bad, n),
            "overall_4xx_rate": pct((bad or 0) - (server or 0), n),
            "overall_5xx_rate": pct(server, n),
            "trend": self.s.series() if trend is None else trend,
            "high_error_uris": self.s.get_top_urls(10, "error")["urls"],
        }

    def bandwidth(self, trend=None):
        s = self.s
        n, valid, size = s.rows("count(*),count(bytes_sent),sum(bytes_sent)").fetchone()
        groups = [
            dict(r)
            for r in s.c.execute(
                f"""select bytes_kind, sum(bytes_sent) bytes,count(*) count
        from logs join sources on sources.id=logs.source_id where {s.where} group by bytes_kind""",
                s.params,
            )
        ]
        if len(groups) > 1:
            size = None
        return {
            "total_bytes": size,
            "coverage": valid / n if n else None,
            "by_kind": groups,
            "avg_bytes_per_request": size / valid if size is not None else None,
            "avg_per_second": size * 1000 / (s.end - s.start)
            if size is not None
            else None,
            "peak_bytes_per_second": s.peak("sum(bytes_sent)")
            if size is not None
            else None,
            "trend": (s.series() if trend is None else trend)
            if size is not None
            else [],
            "top_bandwidth_uris": s.get_top_urls(10, "bytes")["urls"]
            if size is not None
            else [],
        }

    def summary(self):
        p = self.s.series()
        return {
            "time_range": self.s.range,
            "response_time": self.response(),
            "status_codes": self.s.codes(),
            "error_rate": self.errors(p),
            "bandwidth": self.bandwidth(p),
            "health_score": None,
            "health_level": None,
            "recommendations": [],
        }
