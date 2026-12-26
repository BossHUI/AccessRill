"""Create bounded numeric observations. Raw paths, cursors and signed refs stay local."""

from datetime import datetime

from ..log_parser import safe_path
from .guardrails import Stop

UNITS = {
    "total_requests": "requests",
    "count": "requests",
    "server_errors": "requests",
    "client_errors": "requests",
    "valid_count": "requests",
    "status_code": "http",
    "rate_5xx": "%",
    "rate_4xx": "%",
    "percentage": "%",
    "coverage": "fraction",
    "qps": "requests/s",
    "avg_qps": "requests/s",
    "peak_qps": "requests/s",
    "unique_ips": "clients",
    "minutes_without_requests": "minutes",
    "avg_response_time": "ms",
    "response_time_ms": "ms",
    "min_ms": "ms",
    "avg_ms": "ms",
    "max_ms": "ms",
    "peak_minute_hits": "events",
    "p50": "ms",
    "p90": "ms",
    "p95": "ms",
    "p99": "ms",
    "hits": "events",
    "alerts": "events",
}
RULES = {
    "slow",
    "server",
    "endpoint",
    "frequency",
    "client",
    "login",
    "automation",
    "sql_injection",
    "xss",
    "path_traversal",
}


def same_range(actual, expected):
    return all(
        datetime.fromisoformat(actual[k])
        == datetime.fromisoformat(expected[k + "_time"])
        for k in ("start", "end")
    )


def whole_window(fact):
    """Path, bucket, request and other qualified facts are never site totals."""
    return fact.keys() == {"ref", "metric", "value", "unit", "window"}


class Evidence:
    def __init__(self, scope, dataset):
        self.scope, self.dataset = scope, dataset
        self.facts = {}
        self.aliases = {}
        self.pages = {}
        self.observations = []
        self.pinned = {"support": [], "counter": []}

    def alias(self, kind, value):
        for name, item in self.aliases.items():
            if name.startswith(kind) and item == value:
                return name
        name = kind + str(len(self.aliases) + 1)
        self.aliases[name] = value
        return name

    def pin(self, action):
        for side, refs in self.pinned.items():
            for ref in getattr(action, side):
                if ref not in self.facts:
                    raise Stop("unknown_reference")
                if ref not in refs:
                    refs.append(ref)

    def verify(self, claims):
        verified, pending = [], []
        for claim in claims:
            fact = self.facts.get(claim.ref)
            # This store belongs to one task, built only from matched source/windows.
            if fact and all(fact[k] == v for k, v in claim.model_dump().items()):
                verified.append(fact)
            else:
                pending.append(dict(ref=claim.ref, reason="unverified_claim"))
        return verified, pending

    def record(self, tool, args, data):
        scope = self.scope.window()
        if (
            data["source_id"] != scope["source_id"]
            or data["granularity"] != scope["granularity"]
            or data["time_range"]["dataset"] != self.dataset
            or not same_range(data["time_range"], scope)
        ):
            raise Stop("scope_mismatch")
        obs = dict(tool=tool, facts=[], truncated=bool(data.get("truncated")))
        facts = obs["facts"]

        def add(metric, value, window="current", **tags):
            if type(value) not in (int, float):
                return
            ref = "E" + str(len(self.facts) + 1)
            unit = UNITS[metric]
            if window == "delta" and metric == "rate_5xx":
                unit = "percentage_points"
            fact = dict(
                ref=ref, metric=metric, value=value, unit=unit, window=window, **tags
            )
            self.facts[ref] = fact
            facts.append(fact)

        def collect(row, window="current", **tags):
            for k in UNITS:
                if k in row:
                    add(k, row[k], window, **tags)

        def path(row):
            return self.alias("P", safe_path(row))

        if tool == "compare_time_windows":
            base = data["baseline"]["time_range"]
            start, end = (
                datetime.fromisoformat(scope[k]) for k in ("start_time", "end_time")
            )
            if (
                not same_range(data["current"]["time_range"], scope)
                or data["current"]["time_range"]["dataset"] != self.dataset
                or data["current"]["time_range"]["offset_minutes"]
                != data["time_range"]["offset_minutes"]
                or base["offset_minutes"] != data["time_range"]["offset_minutes"]
                or datetime.fromisoformat(base["end"]) != start
                or datetime.fromisoformat(base["start"]) != start - (end - start)
                or base["dataset"] != self.dataset
            ):
                raise Stop("scope_mismatch")
            for window in ("current", "baseline", "delta"):
                collect(data[window], window)
                if data[window].get("reason") in (
                    "no_latency",
                    "empty_window",
                    "range_too_large",
                ):
                    obs[window + "_reason"] = data[window]["reason"]
        elif tool == "detect_anomalies":
            add("hits", data["total"])
            obs["baseline_ready"] = data["baseline"] == "ready"
            for kind, n in data["counts"].items():
                if kind in RULES:
                    add("hits", n, rule=kind)
        elif tool == "get_error_trend":
            add("total_requests", data["total"])
            # Preserve the whole-window numerator even if only the busiest buckets fit.
            errors = sum(r["server_errors"] for r in data["trend"])
            add("server_errors", errors)
            if data["total"]:
                add("rate_5xx", 100 * errors / data["total"])
            rows = sorted(data["trend"], key=lambda r: -r["server_errors"])
            obs["truncated"] = len(rows) > 4
            for row in rows[:4]:
                offset = (
                    datetime.fromisoformat(row["time"]) - self.scope.start_time
                ).total_seconds()
                collect(row, bucket_seconds=offset)
        elif tool in ("get_traffic_stats", "get_latency_stats"):
            collect(data)
            if data["total_requests"] and tool == "get_traffic_stats":
                add("rate_5xx", 100 * data["server_errors"] / data["total_requests"])
            if data.get("reason") in ("no_latency", "range_too_large"):
                obs["reason"] = data["reason"]
        elif tool == "get_top_endpoints":
            for row in data["items"]:
                collect(row, path=path(row["url"]))
            if data.get("affected"):
                target = path(data["items"][0]["url"])
                for group in ("affected", "control"):
                    collect(data[group], path=target, group=group)
                add("hits", data["other_hits"], group="other_paths")
        elif tool == "get_top_clients":
            add("total_requests", data["total_requests"])
            for i, row in enumerate(data["items"], 1):
                collect(row, rank=i)
        elif tool == "get_alerts":
            for state in ("open", "resolved"):
                if args.get("status") in (None, state):
                    add("alerts", data["summary"].get(state, 0), state=state)
        elif tool in ("search_logs", "get_log_evidence"):
            if tool == "search_logs":
                rows = data["items"]
            else:
                rows = [data["item"]] if data["item"] else []
                if not rows:
                    obs["reason"] = "evidence_unavailable"
            for row in rows:
                ref = (
                    self.alias("R", row["evidence_ref"])
                    if tool == "search_logs"
                    else args["evidence_ref"]
                )
                collect(row, path=path(row["request_uri"]), request=ref)
        if data.get("next_cursor"):
            cursor = "C" + str(len(self.pages) + 1)
            self.pages[cursor] = (
                tool,
                {k: v for k, v in args.items() if k != "cursor"},
                data["next_cursor"],
            )
            obs["cursor"] = cursor
        if (
            not facts
            or data.get("total_requests") == 0
            or data.get("total") == 0
            and tool == "get_error_trend"
        ):
            obs.setdefault("reason", "no_results")
        self.observations.append(obs)
        return obs
