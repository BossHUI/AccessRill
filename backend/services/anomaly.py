import json
from collections import Counter, defaultdict, deque
from datetime import UTC, datetime
from hashlib import sha256
from itertools import islice, pairwise
from statistics import mean, pstdev

from .. import config as cfg
from ..log_parser import mask
from .stats import iso


class DetailLimit(ValueError):
    pass


def detection(stats, service_only=False):
    c = stats.c
    q = cfg.ANOMALY_THRESHOLD
    start, end = stats.start, stats.end
    # Avoid allocating the per-IP windows of a range that will need splitting.
    if (
        not service_only
        and c.execute(
            "select 1 from logs where "
            + stats.base
            + " and timestamp>=? and timestamp<? limit 1 offset ?",
            (*stats.values, start - 300000, end, cfg.MAX_DETECTION_ROWS),
        ).fetchone()
    ):
        raise DetailLimit("检测范围含前序记录超过上限，请缩小时间范围")
    # Inspect only matching columns. Bound both the row count and text retained in memory.
    rows = (
        ()
        if service_only
        else c.execute(
            """select id,timestamp,client_ip,substr(request_uri,1,160) path,normalized_path,
        status_code,response_time_ms,user_agent,rule_hits,rule_version from logs where """
            + stats.base
            + " and timestamp>=? and timestamp<? order by timestamp,id limit ?",
            (*stats.values, start - 300000, end, cfg.MAX_DETECTION_ROWS + 1),
        )
    )
    hits = {}
    windows = defaultdict(deque)
    buckets = defaultdict(Counter)
    # Warm up with complete minutes only. Prior history never emits alerts.
    first = start // 60000
    cutoff = (end + 59999) // 60000 if service_only else first
    for m, n, errors in c.execute(
        "select minute,sum(requests),sum(server_errors) from minutes where "
        + stats.base
        + " and minute>=? and minute<? group by minute order by minute",
        (*stats.values, first - 30, cutoff),
    ):
        if service_only and m >= first and (m * 60000 < start or (m + 1) * 60000 > end):
            # A partial bucket may contain records outside the requested interval.
            n, errors = c.execute(
                "select count(*),sum(status_code>=500) from logs where "
                + stats.base
                + " and timestamp>=? and timestamp<?",
                (*stats.values, max(start, m * 60000), min(end, (m + 1) * 60000)),
            ).fetchone()
            if not n:
                continue
        buckets[m].update(n=n, errors=errors)
    paths = Counter()

    def add(
        kind,
        key,
        t,
        severity,
        detail,
        ip=None,
        path=None,
        count=1,
        version=cfg.RULE_VERSION,
    ):
        token = (
            stats.scope_key
            + "|"
            + sha256(f"{version}/{kind}/{key}".encode()).hexdigest()
        )
        if token in hits and hits[token][0] >= count:
            return
        item = {
            "message": detail,
            "ip": mask(ip) if ip else None,
            "path": path,
            "count": count,
            "version": version,
        }
        hits[token] = (
            count,
            (
                stats.dataset,
                token,
                kind,
                severity,
                t,
                json.dumps(item, ensure_ascii=False),
            ),
        )

    for r in rows:
        t, ip, path, code = r["timestamp"], r["client_ip"], r["path"], r["status_code"]
        minute = t // 60000
        active = t >= start
        for seconds, kind, limit in [
            (60, "frequency", q["high_frequency_rpm"]),
            (300, "frequency", q["high_frequency_5min"]),
            (60, "login", q["brute_force_threshold"] - 1),
        ]:
            if kind == "login" and (path != cfg.LOGIN_PATH or code not in (401, 403)):
                continue
            window = windows[ip, seconds, kind]
            while window and window[0][0] <= t - seconds * 1000:
                window.popleft()
            window.append((t, path))
            if active and len(window) > limit:
                title = "登录失败" if kind == "login" else "高频请求"
                add(
                    kind,
                    (ip, minute, seconds),
                    t,
                    "high",
                    f"{seconds} 秒内{title} {len(window)} 次",
                    ip,
                    count=len(window),
                )
            if active and seconds == 60 and kind == "frequency" and len(window) >= 10:
                tail = list(islice(reversed(window), 10))
                if (
                    tail
                    and len({p for _, p in tail}) == 10
                    and len({a[0] - b[0] for a, b in pairwise(tail)}) == 1
                    and tail[0][0] > tail[-1][0]
                ):
                    add(
                        "automation",
                        (ip, minute),
                        t,
                        "low",
                        "等间隔访问 10 个不同资源，疑似自动化",
                        ip,
                        path,
                        10,
                    )
        if not active:
            continue
        b = buckets[minute]
        b["n"] += 1
        b["errors"] += int(code >= 500)
        paths[minute, r["normalized_path"], code >= 500] += 1
        if 400 <= code < 500:
            b["4xx", ip] += 1
            if code == 404:
                b["404", ip, path] += 1
        for kind in filter(None, r["rule_hits"].split(",")):
            add(
                kind,
                r["id"],
                t,
                "high",
                f"URI 规则命中 · HTTP {code}",
                ip,
                path,
                version=r["rule_version"],
            )
        ms = r["response_time_ms"]
        if ms is not None and ms > q["slow_response_ms"]:
            add("slow", r["id"], t, "medium", f"响应耗时 {ms:g} ms", ip, path)
        if r["user_agent"] and r["user_agent"] != "other":
            add(
                "automation",
                (ip, minute),
                t,
                "low",
                "UA 含自动化关键词，身份未确认",
                ip,
                path,
            )

    baseline = deque(maxlen=30)
    now = int(datetime.now(UTC).timestamp() // 60)
    last = None
    for m, b in buckets.items():
        if last is not None and m != last + 1:
            baseline.clear()
        last = m
        t = max(start, m * 60000)
        ratio = b["errors"] / b["n"]
        spike = b["errors"] >= q["service_5xx_per_minute"]
        full = m < now and (m < first or m * 60000 >= start) and (m + 1) * 60000 <= end
        if full and len(baseline) == 30 and b["n"] >= 10:
            spike |= (ratio - mean(baseline)) / max(pstdev(baseline), 0.05) >= 3
        if m < first:
            if full and not spike:
                baseline.append(ratio)
            else:
                baseline.clear()
            continue
        if spike:
            add(
                "server",
                m,
                t,
                "high",
                f"分钟内 5xx 集中出现 · {b['errors']}/{b['n']} ({ratio:.1%})",
                count=b["errors"],
            )
        elif full:
            baseline.append(ratio)
        elif m == first and m * 60000 < start and (m + 1) * 60000 <= end:
            # The first partial interval cannot be used as a full baseline point.
            raw = c.execute(
                "select sum(requests),sum(server_errors) from minutes where "
                + stats.base
                + " and minute=?",
                (*stats.values, m),
            ).fetchone()
            if raw[0] and raw[1] < q["service_5xx_per_minute"]:
                baseline.append(raw[1] / raw[0])
        for k, n in b.items():
            if isinstance(k, tuple) and k[0] == "4xx" and n >= 10:
                distinct = sum(
                    1 for p in b if isinstance(p, tuple) and p[:2] == ("404", k[1])
                )
                add(
                    "client",
                    (m, k[1]),
                    t,
                    "medium",
                    f"一分钟内 {n} 次 4xx，涉及 {distinct} 个 404 路径",
                    k[1],
                    count=n,
                )
    for (m, path, failed), n in paths.items():
        if failed and n >= q["service_5xx_per_minute"]:
            count = n + paths[m, path, False]
            add(
                "endpoint",
                (m, path),
                max(start, m * 60000),
                "medium",
                f"路径 5xx 集中出现 · {n}/{count}",
                path=path,
                count=n,
            )
    return [row for _, row in hits.values()], len(baseline) == 30


def store(db, items, ready):
    def batch(c):
        n = c.executemany(
            """insert into anomaly_alerts(dataset_id,alert_key,alert_type,severity,event_time,details)
            values(?,?,?,?,?,?) on conflict(dataset_id,alert_key) do nothing""",
            chunk,
        ).rowcount
        if n < len(chunk):
            c.executemany(
                """update anomaly_alerts set details=?,event_time=?
               where dataset_id=? and alert_key=? and json_extract(details,'$.count')<json_extract(?,'$.count')""",
                [(details, t, d, k, details) for d, k, _, _, t, details in chunk],
            )
        return n

    n = 0
    for pos in range(0, len(items), cfg.BATCH_SIZE):
        chunk = items[pos : pos + cfg.BATCH_SIZE]
        n += db.write(batch)
    return {
        "total": len(items),
        "inserted": n,
        "existing": len(items) - n,
        "counts": Counter(x[2] for x in items),
        "baseline": "ready" if ready else "insufficient_data",
        "version": cfg.RULE_VERSION,
    }


def alerts(
    s, status=None, kind=None, severity=None, limit=20, cursor=None, *, alert_id=None
):
    where = "dataset_id=? and event_time>=? and event_time<?"
    where += " and instr(alert_key,?)=1"
    args = [s.dataset, s.start, s.end, s.scope_key + "|"]
    for col, val in (
        ("status", status),
        ("alert_type", kind),
        ("severity", severity),
        ("id", alert_id),
    ):
        if val:
            where += " and " + col + "=?"
            args.append(val)
    counts = Counter()
    for st, sev, n in s.c.execute(
        "select status,severity,count(*) from anomaly_alerts where "
        + where
        + " group by status,severity",
        args,
    ):
        counts[st] += n
        if st == "open":
            counts[sev] += n
    if cursor:
        try:
            ts, i = map(int, cursor.split("."))
            if not (-(2**63) <= ts < 2**63 and 0 < i < 2**63):
                raise ValueError
        except ValueError:
            raise ValueError("游标无效") from None
        where += " and (event_time,id)<(?,?)"
        args.extend([ts, i])
    rows = list(
        s.c.execute(
            "select id,event_time,alert_type,severity,details,status from anomaly_alerts where "
            + where
            + " order by event_time desc,id desc limit ?",
            (*args, limit + 1),
        )
    )
    more = (
        f"{rows[limit - 1]['event_time']}.{rows[limit - 1]['id']}"
        if len(rows) > limit
        else None
    )
    return {
        "time_range": s.range,
        "summary": dict(counts),
        "next_cursor": more,
        "items": [
            dict(
                id=r["id"],
                time=iso(r["event_time"]),
                type=r["alert_type"],
                severity=r["severity"],
                status=r["status"],
                **json.loads(r["details"]),
            )
            for r in rows[:limit]
        ],
    }
