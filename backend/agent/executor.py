"""Execute only the existing MCP handlers, with fixed bounds and cooperative SQLite cleanup."""

import asyncio
from threading import Event

from ..mcp_server.server import TOOLS
from .guardrails import Stop

FILTERS = {
    "get_top_endpoints": {"order"},
    "search_logs": {"method", "status_code", "path", "cursor"},
    "get_alerts": {"severity", "status", "cursor"},
    "get_log_evidence": {"evidence_ref"},
}
PAGED = {
    "get_top_endpoints",
    "get_top_clients",
    "search_logs",
    "get_alerts",
    "detect_anomalies",
}

# Only trusted local plans can use these additional filters. Model actions
# always use FILTERS, including when the caller supplies a skill_version.
LOCAL_FILTERS = {
    **FILTERS,
    "get_alerts": {"alert_id", "type"},
    "get_top_endpoints": {"incident"},
    "compare_time_windows": {"traffic"},
    "search_logs": {"incident", "endpoint", "cursor"},
}


def bind(reader, evidence, name, arguments, *, local=False):
    filters = LOCAL_FILTERS if local else FILTERS
    if name not in TOOLS or arguments.keys() - filters.get(name, set()):
        raise Stop("invalid_arguments")
    params = evidence.scope.window()
    args = arguments.copy()
    if name in PAGED:
        params["limit"] = 5
    for field, prefix in (("evidence_ref", "R"), ("path", "P"), ("endpoint", "P")):
        if field in args:
            ref = args[field]
            if (
                not isinstance(ref, str)
                or not ref.startswith(prefix)
                or ref not in evidence.aliases
            ):
                raise Stop("unknown_reference")
            args[field] = evidence.aliases[ref]
    if "cursor" in args:
        cursor = args.pop("cursor")
        if not isinstance(cursor, str) or cursor not in evidence.pages:
            raise Stop("unknown_reference")
        tool, filters, value = evidence.pages[cursor]
        if tool != name or filters != {
            k: v for k, v in arguments.items() if k != "cursor"
        }:
            raise Stop("invalid_arguments")
        args["cursor"] = value
    if "method" in args and args["method"] not in (
        "GET",
        "HEAD",
        "POST",
        "PUT",
        "PATCH",
        "DELETE",
        "OPTIONS",
    ):
        raise Stop("invalid_arguments")
    params.update(args)
    try:
        validated = reader.validate(name, params)
    except (ValueError, TypeError, OverflowError):
        raise Stop("invalid_arguments") from None
    return params, validated.model_dump_json(exclude_none=True)


async def execute(reader, name, params):
    interrupted = Event()
    running = asyncio.create_task(
        asyncio.to_thread(reader.call, name, params, cancelled=interrupted.is_set)
    )
    try:
        await asyncio.wait({running})
        return running.result().structuredContent
    except asyncio.CancelledError:
        interrupted.set()
        # Never release the task or retry until the read snapshot has closed.
        await asyncio.gather(running, return_exceptions=True)
        raise
