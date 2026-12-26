from datetime import UTC, datetime, timedelta

from pydantic import AwareDatetime, Field, model_validator

from ..models import Window
from ..services.performance import PerformanceService
from ..services.stats import StatsService, iso, pct
from .diagnostics import contributors

MAX_CODE_GROUPS = 4096


class Comparison(Window):
    traffic: bool = Field(False, description="比较相对时间桶、路径、掩码网段的增量")
    start_time: AwareDatetime
    end_time: AwareDatetime
    baseline_start_time: AwareDatetime | None = Field(
        None, description="可选历史基线起点，缺省取紧邻的等长前窗"
    )
    baseline_end_time: AwareDatetime | None = None

    @model_validator(mode="after")
    def comparable(self):
        if (self.baseline_start_time is None) != (self.baseline_end_time is None):
            raise ValueError("基线起止时间须成对指定")
        if self.baseline_start_time is not None and (
            self.baseline_end_time > self.start_time
            or self.baseline_end_time - self.baseline_start_time
            != self.end_time - self.start_time
        ):
            raise ValueError("基线必须早于当前窗口且等长")
        return self


def get_error_trend(s):
    """返回每个有请求的时间桶内的请求数、状态码分布、4xx 和 5xx 百分比。"""
    trend = s.series()
    codes = {point["time"]: {} for point in trend}
    for t, code, n in s.rows(
        f"{s.bucket(s.unit)} t,status_code,count(*)",
        "group by t,status_code order by t,status_code limit ?",
        (MAX_CODE_GROUPS + 1,),
    ):
        codes[iso(t)][str(code)] = n
    if sum(map(len, codes.values())) > MAX_CODE_GROUPS:
        raise ValueError("状态码分组过多")
    for point in trend:
        point["status_codes"] = codes[point["time"]]
    return {"trend": trend, "total": sum(p["count"] for p in trend)}


def get_latency_stats(s):
    """返回耗时分位数、样本覆盖率、分布和慢路径。缺失耗时或超过分位数上限时返回 reason。"""
    values = PerformanceService(s).response()
    values["p50"] = values["median"]
    return values


def summary(s):
    n, errors, observed = s.rows(
        "count(*),sum(status_code>=500),count(distinct timestamp/60000)"
    ).fetchone()
    latency = PerformanceService(s).latency()
    minutes = (s.end - 1) // 60000 - s.start // 60000 + 1
    return {
        "time_range": s.range,
        "total_requests": n,
        "server_errors": errors or 0,
        "minutes_without_requests": minutes - observed,
        "qps": n * 1000 / (s.end - s.start) if n else None,
        "rate_5xx": pct(errors, n),
        "p95": latency["p95"],
        "valid_count": latency["valid_count"],
        "coverage": latency["coverage"],
        "reason": latency["reason"] if n else "empty_window",
    }


def compare_time_windows(s):
    """同一来源对比等长历史窗口，返回当前值减基线值。5xx 差值单位为百分点，无请求分钟不代表采集故障。"""
    q = s.q
    base = Window(
        source_id=q.source_id,
        start_time=q.baseline_start_time
        or datetime.fromtimestamp(s.start / 1000, UTC)
        - timedelta(milliseconds=s.end - s.start),
        end_time=q.baseline_end_time or q.start_time,
        granularity=q.granularity,
    )
    before = StatsService(s.c, s.db, base)
    if before.end - before.start != s.end - s.start:
        raise ValueError("基线时长不一致")
    current, baseline = summary(s), summary(before)
    delta = {}
    for metric in ("qps", "rate_5xx", "p95"):
        a, b = current[metric], baseline[metric]
        delta[metric] = a - b if a is not None and b is not None else None
    result = {"current": current, "baseline": baseline, "delta": delta}
    if q.traffic:
        result["contributors"] = contributors(s, before)
    return result
