import base64
import hmac
import logging
import re
import secrets

import anyio
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from .users import derive


def require_admin(request: Request):
    if request.state.role != "admin":
        raise HTTPException(403, "需要管理员权限")


def local(scope, headers):
    peer = (scope.get("client") or ("",))[0]
    host = headers.get(b"host", b"").lower()
    return peer in ("127.0.0.1", "::1") and re.fullmatch(
        rb"(localhost|127\.0\.0\.1|\[::1\])(:[0-9]+)?", host
    )


def action(scope):
    path = scope["path"].rstrip("/")
    if path == "/api/logs/export":
        return "export"
    if scope["method"] == "POST" and path.startswith("/api/settings/"):
        return {
            "/api/settings/formats": "template",
            "/api/settings/preview": "preview",
            "/api/settings/files": "source",
            "/api/settings/pause": "pause",
        }.get(path, "write")
    if scope["method"] == "POST":
        if path.startswith("/api/diagnostics/"):
            return "review" if path.endswith("/review") else "diagnose"
        return {"/api/data/import": "import", "/api/anomaly/detect": "detect"}.get(
            path, "resolve" if path.endswith("/resolve") else "write"
        )


def record(db, username, operation, status):
    def save(c):
        c.execute(
            "insert into audit(dataset_id,username,action,status) values(?,?,?,?)",
            (db.dataset, username, operation, status),
        )
        c.execute("delete from audit where id <= last_insert_rowid()-10000")

    try:
        db.write(save)
    except Exception:  # noqa: BLE001 - the HTTP response has already been sent
        logging.getLogger(__name__).error(
            "audit write failed for %s (%s)", operation, status
        )


class Access:
    def __init__(self, app, installation):
        self.app = app
        self.installation = installation
        self.key = secrets.token_bytes(32)
        self.cache = {}
        self.limit = anyio.CapacityLimiter(1)

    @property
    def users(self):
        return self.installation.users

    async def authenticate(self, header):
        scheme, _, token = header.partition(b" ")
        if scheme.lower() != b"basic" or len(token) > 2048:
            return None
        try:
            name, sep, password = base64.b64decode(token, validate=True).partition(b":")
            name = name.decode("ascii")
        except ValueError:
            return None
        if not sep or name not in self.users:
            return None
        # Cache at most one keyed verifier per configured account, never the header.
        tag = hmac.digest(self.key, token, "sha256")
        if not hmac.compare_digest(self.cache.get(name, b""), tag):
            user = self.users[name]
            value = await anyio.to_thread.run_sync(
                derive, password, bytes.fromhex(user["salt"]), limiter=self.limit
            )
            if not hmac.compare_digest(value.hex(), user["pbkdf2_sha256"]):
                return None
            self.cache[name] = tag
        return name

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or (
            scope["method"] == "GET" and scope["path"] in ("/healthz", "/readyz")
        ):
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])

        def deny(code):
            return JSONResponse(
                {
                    "code": code,
                    "message": "需要登录" if code == 401 else "无操作权限",
                    "data": None,
                },
                status_code=code,
                headers={
                    "WWW-Authenticate": 'Basic realm="Nginx Logs", charset="UTF-8"'
                }
                if code == 401
                else None,
            )

        if scope["path"] == "/setup":
            if self.installation.pending:
                return await self.app(scope, receive, send)
            return await JSONResponse({"message": "初始化已关闭"}, status_code=404)(
                scope, receive, send
            )
        if self.installation.pending:
            if scope["path"] == "/" and scope["method"] == "GET":
                return await RedirectResponse("/setup")(scope, receive, send)
            return await deny(403)(scope, receive, send)
        if self.users:
            name = await self.authenticate(headers.get(b"authorization", b""))
            if not name:
                return await deny(401)(scope, receive, send)
            role = self.users[name]["role"]
        elif local(scope, headers):
            name, role = "local", "admin"
        else:
            return await deny(403)(scope, receive, send)
        scope.setdefault("state", {}).update(username=name, role=role)
        operation = action(scope)
        status = 500

        async def respond(event):
            nonlocal status
            if event["type"] == "http.response.start":
                status = event["status"]
                event["headers"].append((b"x-content-type-options", b"nosniff"))
                if not scope["path"].startswith("/static/"):
                    event["headers"].append((b"cache-control", b"private, no-store"))
                    event["headers"].append((b"x-frame-options", b"DENY"))
            await send(event)

        try:
            if role != "admin" and scope["method"] not in ("GET", "HEAD"):
                return await deny(403)(scope, receive, respond)
            await self.app(scope, receive, respond)
        finally:
            if operation:
                await anyio.to_thread.run_sync(
                    record, scope["app"].state.db, name, operation, status
                )
