"""Run a bounded diagnostic task from a trusted local process."""

import argparse
import asyncio
import json
import sqlite3

import httpx

from ..config import Settings
from ..mcp_server.server import Reader
from .guardrails import Budget, Scope
from .planner import SKILLS, SkillTask
from .providers import ChatModel, MockModel
from .runtime import Task


def finish_overview(context):
    claims = []
    for fact in context["history"][-1]["facts"]:
        if fact["metric"] in ("total_requests", "server_errors"):
            claims.append(dict(fact, unit="requests"))
    return dict(tool="finish", claims=claims)


def main():
    parser = argparse.ArgumentParser(description="AccessRill 本地只读诊断")
    parser.add_argument("--source-id", required=True, type=int)
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--actor", default="local")
    parser.add_argument(
        "--memory", action="store_true", help="保存技能报告并检索历史事件"
    )
    parser.add_argument(
        "--granularity", choices=["minute", "hour", "day"], default="hour"
    )
    entry = parser.add_mutually_exclusive_group()
    entry.add_argument(
        "--question", help="本地选择单项诊断技能，时间与来源以命令行参数为准"
    )
    entry.add_argument("--alert-id", type=int)
    entry.add_argument("--skill", choices=SKILLS.values())
    parser.add_argument(
        "--focus",
        choices=["overview", "errors", "latency", "traffic"],
        default="overview",
    )
    parser.add_argument(
        "--strategy", choices=["full", "sliding", "mask", "summary"], default="full"
    )
    parser.add_argument(
        "--mode", choices=["rules", "mock", "local", "cloud"], default="rules"
    )
    parser.add_argument("--cost-microusd", type=int, default=0)
    args = parser.parse_args()
    diagnostic = any(x is not None for x in (args.question, args.alert_id, args.skill))
    if args.memory and not diagnostic:
        parser.error("--memory 需要指定诊断技能、问题或告警")
    if diagnostic and (args.mode != "rules" or args.focus != "overview"):
        parser.error("技能使用本地规则并自行选择分析重点，请省略 --mode 和 --focus")
    try:
        scope = Scope(
            actor=args.actor,
            source_id=args.source_id,
            start_time=args.start,
            end_time=args.end,
            focus=args.focus,
            strategy=args.strategy,
            granularity=args.granularity,
            skill_version="diagnostics-v1" if diagnostic else "general-v1",
        )
        reader = Reader(Settings.env(), scope.source_id)
        memory = None
        if args.memory:
            from .memory import Memory

            memory = Memory(reader, args.actor)
        budget = Budget(cost_microusd=args.cost_microusd)
    except (ValueError, OSError, sqlite3.Error):
        parser.error("请检查数据库、来源、带时区的时间窗口及预算")
    model = None
    try:
        if args.mode == "mock":
            model = MockModel([{"tool": "get_traffic_stats"}, finish_overview])
        if args.mode in ("local", "cloud"):
            model = ChatModel.configured(args.mode)
    except (ValueError, KeyError, httpx.InvalidURL):
        # Invalid configuration must never cause a call to an alternative endpoint.
        model = None
    if diagnostic:
        try:
            task = SkillTask(
                reader,
                scope,
                question=args.question,
                alert_id=args.alert_id,
                skill=args.skill,
                memory=memory,
                budget=budget,
            )
        except ValueError as exc:
            parser.error(str(exc))
    else:
        task = Task(reader, scope, model, budget=budget)
    try:
        report = asyncio.run(task.run())
    except (ValueError, OSError, LookupError, sqlite3.Error):
        parser.error("报告保存或回查失败，请检查来源、授权与记忆库")
    if args.mode in ("local", "cloud") and report["reason"] == "rules_only":
        report["reason"] = "model_not_configured"
        report["missing"][0] = report["reason"]
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["state"] == "failed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
