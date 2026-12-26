"""Inspect or review one authorized source from a trusted local terminal."""

import argparse
import json
import sqlite3

from ..config import Settings
from ..mcp_server.server import Reader
from .memory import Memory
from .report import INCIDENTS


def main():
    parser = argparse.ArgumentParser(description="AccessRill 本地诊断记忆")
    parser.add_argument("--source-id", type=int, required=True)
    parser.add_argument("--actor", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    search = commands.add_parser("search")
    search.add_argument("--type", choices=INCIDENTS.values(), required=True)
    search.add_argument("--endpoint")
    search.add_argument("--start", required=True)
    search.add_argument("--end", required=True)
    commands.add_parser("report").add_argument("task_id")
    evidence = commands.add_parser("evidence")
    evidence.add_argument("task_id")
    evidence.add_argument("evidence_id", type=int)
    for name in ("confirm", "correct", "revoke"):
        review = commands.add_parser(name)
        review.add_argument("task_id")
        review.add_argument("--version", type=int, required=True)
        review.add_argument("--action", required=True)
        review.add_argument("--result", required=True)
        review.add_argument("--basis", required=True)
        if name != "revoke":
            review.add_argument("--cause", required=True)
            review.add_argument("--candidate")
    args = parser.parse_args()
    try:
        reader = Reader(Settings.env(), args.source_id)
        memory = Memory(reader, args.actor, can_review=lambda scope: True)
        if args.command == "search":
            data = memory.search(args.type, args.endpoint, args.start, args.end)
        elif args.command == "report":
            data = memory.report(args.task_id)
        elif args.command == "evidence":
            data = memory.evidence(args.task_id, args.evidence_id)
        else:
            data = memory.review(
                args.task_id,
                args.command,
                args.version,
                action=args.action,
                result=args.result,
                basis=args.basis,
                cause=getattr(args, "cause", None),
                candidate=getattr(args, "candidate", None),
            )
    except (ValueError, LookupError, OSError, sqlite3.Error):
        parser.error("操作失败，请检查授权、来源、报告、有效证据、脱敏输入与最新版本")
    print(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
