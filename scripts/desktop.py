"""Console entry point for the Windows standalone distribution."""

import os
import socket
import sys
from pathlib import Path

import uvicorn


def main():
    folder = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "AccessRill"
    os.environ.setdefault("NGX_DB", str(folder / "accessrill.db"))
    from backend.app import app

    port = int(os.getenv("NGX_PORT", "8000"))
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            print(
                f"端口 {port} 不可用。请先关闭其他实例或设置 NGX_PORT。",
                file=sys.stderr,
            )
            return 1
        print(
            f"AccessRill {app.version}   http://127.0.0.1:{port}/   Ctrl+C 停止",
            flush=True,
        )
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                access_log=False,
                proxy_headers=False,
                lifespan="on",
                loop="asyncio",
                http="h11",
                ws="none",
            )
        )
        server.run(sockets=[sock])
        return 0 if server.started else 1


if __name__ == "__main__":
    sys.exit(main())
