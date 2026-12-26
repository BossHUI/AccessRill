import argparse
import logging
import sqlite3

import anyio
from mcp.server.stdio import stdio_server

from ..config import Settings
from .server import Reader, make_server


async def serve(reader):
    server = make_server(reader)
    async with stdio_server() as (incoming, outgoing):
        await server.run(incoming, outgoing, server.create_initialization_options())


def main():
    parser = argparse.ArgumentParser(description="AccessRill 只读 MCP 服务（stdio）")
    parser.add_argument(
        "--source-id", required=True, type=int, help="授权的单个来源 ID"
    )
    args = parser.parse_args()
    # SDK warnings for malformed input may contain client-provided text.
    logging.getLogger("mcp").setLevel(logging.CRITICAL)
    try:
        reader = Reader(Settings.env(), args.source_id)
    except (ValueError, sqlite3.Error, OSError):
        parser.error("请检查数据库、数据集及授权来源，需已初始化的版本 3 数据库")
    anyio.run(serve, reader)


if __name__ == "__main__":
    main()
