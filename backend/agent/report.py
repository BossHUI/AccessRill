"""Project local skill observations into a replayable incident and a live view."""

import hashlib
import json
from datetime import datetime
from itertools import pairwise

from ..log_parser import safe_path

INCIDENTS = {"5xx": "http_5xx", "slow": "slow_request", "traffic": "traffic_spike"}


def sample(item, query, request):
    return dict(
        ref=query,
        request=request,
        time=item["time"],
        method=item["request_method"],
        path=item["request_uri"],
        network=item["client_ip"],
        status=item["status_code"],
        ms=item["response_time_ms"],
    )


def fingerprint(row):
    return hashlib.sha256(json.dumps(row, sort_keys=True).encode()).digest()


def incident(report):
    loc = report["location"]
    if not loc or report["state"] != "completed":
        return {}
    obs = report["observed"]
    current = obs["comparison"]["current"]
    kind = INCIDENTS[loc["incident"]]
    endpoint = loc.get("endpoint", loc.get("path"))
    if kind == "traffic_spike":
        first, last = (loc["peak"][k] for k in ("start", "end"))
        symptoms = [
            f"窗口内 {current['total_requests']} 次请求，前窗 {obs['comparison']['baseline']['total_requests']} 次"
        ]
    else:
        first, last = loc["first"], loc["last"]
        hit = obs["impact"]["affected"]
        label = "5xx" if kind == "http_5xx" else "慢请求"
        symptoms = [
            f"{endpoint} 命中 {hit['count']} 次{label}，窗口共 {current['total_requests']} 次请求"
        ]
        if len(loc.get("methods", {})) == len(loc.get("status_codes", {})) == 1:
            method = next(iter(loc["methods"]))
            code = next(iter(loc["status_codes"]))
            symptoms.append(f"命中请求均为 {method} {endpoint}，返回 HTTP {code}")
        examples = obs["examples"]
        rows = examples["items"]
        if (
            examples["complete"]
            and len(rows) > 1
            and all(
                millis(b["time"]) - millis(a["time"]) == 1000 for a, b in pairwise(rows)
            )
        ):
            symptoms.append("首末命中请求之间每秒一次")
        if hit["valid_count"]:
            symptoms.append(f"命中请求耗时 {hit['min_ms']:g}–{hit['max_ms']:g} ms")
        if examples["increasing_ms"]:
            symptoms.append("命中样本耗时逐次增加")
        if kind == "http_5xx":
            peak = obs["http"]["peak_errors"]
            others = peak["count"] - peak["server_errors"]
            symptoms.append(
                f"{peak['time']} 起的统计桶共 {peak['count']} 次请求，"
                f"5xx 占 {peak['rate_5xx']:.2f}%，其余 {others} 次未见 5xx"
            )
            if others < 20:
                report["limitations"].append(
                    "峰值桶内非 5xx 样本有限，无法确认其他服务全程正常。"
                )
    return dict(
        incident_type=kind, endpoint=endpoint, first=first, last=last, symptoms=symptoms
    )


def snapshot(result):
    # Detach from mutable working memory. Only the reference table retains
    # signed locators. Rebuild request samples on demand after checking access.
    report = json.loads(json.dumps(result, allow_nan=False))
    event = incident(report)
    report.update(event)
    refs = report["references"]
    report["references"] = {k: v for k, v in refs.items() if k.startswith("P")}
    examples = report["observed"].get("examples", {})
    links = [
        (row["request"], row["ref"], refs[row["request"]], fingerprint(row))
        for row in examples.pop("items", [])
    ]
    return report, links


def request_view(link, resolved):
    status, item = resolved["status"], resolved["item"]
    if item:
        item["request_uri"] = safe_path(item["request_uri"])
        row = sample(item, link["query_ref"], link["alias"])
        if fingerprint(row) != link["digest"]:
            status, item = "changed", None
    return dict(
        evidence_id=link["id"],
        request=link["alias"],
        ref=link["query_ref"],
        status=status,
        item=item,
    )


def attach_requests(report, requests):
    report["evidence"] = [{k: v for k, v in r.items() if k != "item"} for r in requests]
    active = [r for r in requests if r["status"] == "available"]
    ids = [r["evidence_id"] for r in active]
    report["evidence_ids"] = ids
    report["evidence_valid"] = bool(active) and len(active) == len(requests)
    if report["location"]:
        report["location"]["evidence_ids"] = ids
    examples = report["observed"].get("examples")
    if examples is not None:
        examples["items"] = [
            dict(
                sample(r["item"], r["ref"], r["request"]), evidence_id=r["evidence_id"]
            )
            for r in active
        ]
        if not requests:
            report["limitations"].append("未取得对应请求样本，仅保留聚合统计。")
        elif not report["evidence_valid"]:
            examples.update(complete=False, verified_request=None, increasing_ms=None)
            report["limitations"].append("部分请求已失效，统计与诊断轨迹仅为历史快照。")


def prioritize(report, history):
    """Recompute on every replay. Never materialize another incident's cause."""
    report["similar_events"] = history
    order = {}
    for event in history:
        if event["verification_status"] == "confirmed" and event["candidate"]:
            order.setdefault(event["candidate"], event)
    rank = {name: i for i, name in enumerate(order)}
    report["hypotheses"].sort(key=lambda h: rank.get(h["candidate"], len(order)))
    report["verification_plan"] = [
        dict(
            candidate=h["candidate"],
            next_query=h["next_query"],
            historical_match=h["candidate"] in order,
            source={k: order[h["candidate"]][k] for k in ("task_id", "version")}
            if h["candidate"] in order
            else None,
        )
        for h in report["hypotheses"]
    ]


def millis(time):
    return round(datetime.fromisoformat(time).timestamp() * 1000)
