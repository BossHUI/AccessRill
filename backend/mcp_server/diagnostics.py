"""Bounded, optional drill-downs for the existing read-only tools."""

from typing import Literal

from ..config import ANOMALY_THRESHOLD
from ..log_parser import mask
from ..services.stats import iso, pct

Incident = Literal["5xx", "slow"]


def predicate(kind):
    if kind == "5xx":
        return "status_code>=?"
    return "response_time_ms>?"


def threshold(kind):
    return 500 if kind == "5xx" else ANOMALY_THRESHOLD["slow_response_ms"]


def profile(s):
    """Rank by incident count, then compare the leading path with all other paths."""
    kind = s.q.incident
    condition = predicate(kind)
    bound = threshold(kind)
    # The only expressions interpolated here are fixed by the server.
    rows = s.c.execute(
        f"""select normalized_path url,count(*) count,
        sum(status_code between 400 and 499) client_errors,
        sum(status_code>=500) server_errors,100.0*avg(status_code>=500) rate_5xx,
        count(response_time_ms) valid_count,coalesce(sum({condition}),0) hits
        from logs where {s.where} group by normalized_path
        order by hits desc,count desc,url limit ?""",
        (bound, *s.params, s.q.limit + 1),
    ).fetchall()
    items = [dict(row) for row in rows[: s.q.limit]]
    result = dict(items=items, truncated=len(rows) > len(items))
    if not items or not items[0]["hits"]:
        return result
    path = items[0]["url"]

    def timings(where, args):
        data = dict(
            s.rows(
                """count(*) count,count(response_time_ms) valid_count,
            min(response_time_ms) min_ms,avg(response_time_ms) avg_ms,
            max(response_time_ms) max_ms,count(distinct client_ip) unique_ips,
            count(case when response_time_ms<100 then 1 end) under_100_ms,
            count(case when response_time_ms between 100 and 1000 then 1 end) from_100_to_1000_ms,
            count(case when response_time_ms>1000 then 1 end) over_1000_ms,
            min(timestamp) first_ms,max(timestamp) last_ms""",
                "and " + where,
                args,
            ).fetchone()
        )

        data["first"] = iso(data.pop("first_ms"))
        data["last"] = iso(data.pop("last_ms"))
        return data

    target = "normalized_path=? and " + condition
    hits = timings(target, (path, bound))
    hits["peak_minute_hits"] = s.rows(
        "count(*) n",
        f"and {target} group by timestamp/60000 order by n desc limit 1",
        (path, bound),
    ).fetchone()[0]
    control = (
        "status_code between 200 and 299" if kind == "5xx" else "response_time_ms<=?"
    )
    controls = timings(
        "normalized_path=? and " + control, (path,) if kind == "5xx" else (path, bound)
    )
    other = s.rows(
        "count(*)", "and normalized_path<>? and " + condition, (path, bound)
    ).fetchone()[0]
    s.c.create_function("masked", 1, mask, deterministic=True)
    networks = [
        dict(r)
        for r in s.rows(
            "masked(client_ip) network,count(*) count",
            f"and {target} group by network order by count desc,network limit 5",
            (path, bound),
        )
    ]
    result.update(
        affected=hits,
        control=controls,
        other_hits=other,
        networks=networks,
        total_requests=s.rows("count(*)").fetchone()[0],
    )
    return result


def contributors(s, before):
    """Group matching keys across windows before ranking. Use relative buckets."""
    s.c.create_function("masked", 1, mask, deterministic=True)

    def rank(key, expr, offset=None):
        def side(window, current):
            params = (window.start, s.unit) if key == "bucket" else ()
            start = window.start + (offset or 0)
            end = window.end if offset is None else min(window.end, start + s.unit)
            return (
                f"select {expr} label,{current} active from logs where {window.where}",
                (*params, *window.values, start, end),
            )

        a, args = side(s, 1)
        b, previous = side(before, 0)
        rows = s.c.execute(
            f"""select label,sum(active) n,count(*)-sum(active) old,
                2*sum(active)-count(*) growth from ({a} union all {b})
                group by label order by growth desc,n desc,label limit 6""",
            (*args, *previous),
        )
        return [
            {
                key: label,
                "current": n,
                "baseline": old,
                "delta": growth,
                "growth_pct": pct(growth, old),
            }
            for label, n, old, growth in rows
        ]

    def breakdown(offset=None):
        paths = rank("path", "normalized_path", offset)
        networks = rank("network", "masked(client_ip)", offset)
        return dict(
            path=paths[:5],
            network=networks[:5],
            truncated=max(len(paths), len(networks)) > 5,
        )

    buckets = rank("bucket", "(timestamp-?)/?")
    result = breakdown()
    result["bucket"] = buckets[:5]
    result["buckets_truncated"] = len(buckets) > 5
    if buckets:
        result["peak_groups"] = breakdown(buckets[0]["bucket"] * s.unit)
    for row in result["bucket"]:
        offset = row["bucket"] * s.unit
        row["bucket"] = dict(
            start=iso(s.start + offset),
            end=iso(min(s.end, s.start + offset + s.unit)),
            baseline_start=iso(before.start + offset),
        )
    return result
