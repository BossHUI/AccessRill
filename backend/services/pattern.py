import itertools
from statistics import mean, pstdev

from .stats import UNITS


def peaks(stats):
    points = stats.series(UNITS["hour"])
    observed = max(points, key=lambda r: r["count"], default=None)
    # Missing time buckets cannot be assumed to be idle traffic.
    from datetime import datetime

    times = [
        round(datetime.fromisoformat(r["time"]).timestamp() * 1000) for r in points
    ]
    valid = [
        r
        for t, r in zip(times, points)
        if t >= stats.start and t + 3600000 <= stats.end
    ]
    if len(valid) < 3 or any(b - a != 3600000 for a, b in itertools.pairwise(times)):
        return {"highest": observed, "peaks": [], "reason": "insufficient_data"}
    counts = [r["count"] for r in valid]
    threshold = mean(counts) + 1.5 * pstdev(counts)
    return {
        "highest": observed,
        "peaks": [r for r in valid if r["count"] > threshold],
        "threshold": threshold,
        "overall_avg": mean(counts),
        "overall_std": pstdev(counts),
        "periodic_pattern": None,
    }


def hotspots(stats):
    return {
        "url_hotspots": stats.get_top_urls(10)["urls"],
        "ip_hotspots": stats.get_top_ips(10)["ips"],
        "time_hotspots": sorted(stats.series(UNITS["hour"]), key=lambda p: -p["count"])[
            :10
        ],
    }
