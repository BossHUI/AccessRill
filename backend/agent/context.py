"""Views over the same evidence ledger. Compaction never mutates the ledger."""

from .evidence import whole_window


def project(evidence):
    mode = evidence.scope.strategy
    history = evidence.observations
    rows = []
    for i, observation in enumerate(history):
        latest = i == len(history) - 1
        if mode == "sliding" and i < len(history) - 2:
            continue
        row = observation.copy()
        if mode == "mask" and not latest:
            row.pop("facts")
            row["masked"] = True
        elif mode == "summary" and not latest:
            # Keep one actual maximum per metric/window, including its qualifiers
            # and ref. Never turn a derived average into a citable observation.
            maxima = {}
            for fact in row["facts"]:
                key = (fact["window"], fact["metric"])
                if key not in maxima or fact["value"] > maxima[key]["value"]:
                    maxima[key] = fact
            row["facts"] = list(maxima.values())
            row["summary"] = "max_by_metric"
        rows.append(row)
    # Keep key metrics even when older observations are hidden. Explicitly cited
    # supporting/counter facts always survive with their full units and qualifiers.
    key = {}
    for f in evidence.facts.values():
        if f["metric"] in (
            "total_requests",
            "hits",
            "server_errors",
            "p95",
            "rate_5xx",
            "avg_qps",
            "coverage",
        ) and whole_window(f):
            key[f["window"], f["metric"]] = f
    shown = {f["ref"] for row in rows for f in row.get("facts", ())}
    result = dict(
        focus=evidence.scope.focus,
        granularity=evidence.scope.granularity,
        history=rows,
        key_metrics=[f for f in key.values() if f["ref"] not in shown],
    )
    for side, refs in evidence.pinned.items():
        result[side] = [evidence.facts[r] for r in refs]
    return result
