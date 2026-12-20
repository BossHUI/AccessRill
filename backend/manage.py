"""Backup, verify, restore and prune local SQLite databases."""

import argparse
import json
import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .config import DB_PATH
from .maintenance import instance_lock
from .services.retention import delete_batch


def connect(path, mode="ro"):
    return sqlite3.connect(
        path.resolve().as_uri() + "?mode=" + mode, uri=True, timeout=5
    )


def validate(c):
    version = c.execute("pragma user_version").fetchone()[0]
    if version not in (1, 2, 3):
        raise ValueError("数据库版本不支持")
    c.execute(
        "select logs.id,sources.source_key,logs.timestamp from logs join sources on logs.source_id=sources.id limit 0"
    )
    c.execute("select event_time,dataset_id from anomaly_alerts limit 0")
    if (
        c.execute("pragma quick_check").fetchone()[0] != "ok"
        or c.execute("pragma foreign_key_check").fetchone()
    ):
        raise ValueError("数据库完整性检查未通过")
    return version


def copy_db(source, target):
    with closing(connect(source)) as src:
        if src.execute("pragma user_version").fetchone()[0] not in (1, 2, 3):
            raise ValueError("需要平台数据库")
        target.parent.mkdir(parents=True, exist_ok=True)
        if any(Path(str(target) + s).exists() for s in ("-wal", "-shm", "-journal")):
            raise FileExistsError("目标存在数据库附属文件，请改用新路径")
        os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600))
        try:
            with closing(connect(target, "rw")) as dest:
                src.backup(dest, pages=128)
                dest.execute("pragma journal_mode=delete")
                version = validate(dest)
        except BaseException:
            target.unlink(missing_ok=True)
            raise
    return {"file": str(target), "schema": version, "verified": True}


def prune(path, dataset, days, apply=False, now=None, include_summary=False):
    if dataset not in ("demo", "live") or not 1 <= days <= 36500:
        raise ValueError("请指定数据集和 1–36500 天的保留期")
    before = (now or datetime.now(UTC)) - timedelta(days=days)
    args = (dataset, int(before.timestamp() * 1000))
    logs = "from logs where source_id in (select id from sources where dataset_id=?) and timestamp<?"
    alerts = "from anomaly_alerts where dataset_id=? and event_time<?"
    with instance_lock(path), closing(connect(path, "rw" if apply else "ro")) as c:
        if c.execute("pragma user_version").fetchone()[0] != 3:
            raise ValueError("请先备份并通过新版服务升级数据库")
        report = {
            "dataset": dataset,
            "before": before.isoformat(),
            "applied": apply,
            "logs": c.execute("select count(*) " + logs, args).fetchone()[0],
            "alerts": c.execute("select count(*) " + alerts, args).fetchone()[0],
        }
        ranges = {"details": args[1], "alerts": args[1]}
        if include_summary:
            ranges["summaries"] = args[1] // 60000
            report["summaries"] = c.execute(
                "select count(*) from minutes where source_id in (select id from sources where dataset_id=?) and minute<?",
                (dataset, ranges["summaries"]),
            ).fetchone()[0]
        if apply:
            for kind, limit in ranges.items():
                while True:
                    with c:
                        c.execute("begin immediate")
                        if not delete_batch(c, kind, dataset, limit):
                            break
    return report


def main():
    parser = argparse.ArgumentParser(
        description="日志数据库维护。恢复和备份只创建新文件"
    )
    parser.add_argument("--db", type=Path, default=Path(os.getenv("NGX_DB", DB_PATH)))
    commands = parser.add_subparsers(dest="cmd", required=True)
    commands.add_parser("backup").add_argument("target", type=Path)
    commands.add_parser("verify")
    restore = commands.add_parser("restore")
    restore.add_argument("source", type=Path)
    restore.add_argument("target", type=Path)
    clean = commands.add_parser("prune")
    clean.add_argument("--dataset", choices=["live", "demo"], required=True)
    clean.add_argument("--days", type=int, required=True)
    clean.add_argument("--apply", action="store_true")
    clean.add_argument(
        "--include-summary", action="store_true", help="同时清理已完全过期的分钟汇总"
    )
    a = parser.parse_args()
    try:
        if a.cmd == "prune":
            report = prune(
                a.db, a.dataset, a.days, a.apply, include_summary=a.include_summary
            )
        elif a.cmd == "verify":
            with closing(connect(a.db)) as c:
                report = {"verified": True, "schema": validate(c)}
        else:
            report = copy_db(a.source if a.cmd == "restore" else a.db, a.target)
    except (ValueError, RuntimeError, OSError, sqlite3.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
