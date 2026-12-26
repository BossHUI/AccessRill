import logging
import os
import sqlite3
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from starlette.exceptions import HTTPException

from . import config as cfg
from .access import Access
from .collectors.csv_importer import CSVImporter
from .collectors.file_watcher import WatchGroup
from .database import Busy, Database
from .installation import Enrollment, Installation
from .maintenance import instance_lock
from .routers import (
    anomaly,
    dashboard,
    data,
    logs,
    operations,
    pattern,
    performance,
    reports,
    stats,
)
from .routers import settings as settings_routes
from .routers.deps import Cache
from .services.monitor import Monitor
from .services.retention import Retention

ROOT = cfg.PROJECT_ROOT / "frontend"
templates = Jinja2Templates(directory=ROOT / "templates")


def error(status, message, progress=None):
    return JSONResponse(
        {"code": status, "message": message, "data": progress},
        status_code=status,
        headers={"Retry-After": "2"} if status == 429 else None,
    )


class UploadGuard:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "POST":
            headers = dict(scope["headers"])
            origin = headers.get(b"origin")
            if (
                scope["path"].startswith(("/api/settings/", "/api/diagnostics/"))
                or scope["path"] == "/setup"
            ):
                length = headers.get(b"content-length", b"")
                if (
                    not length.isdigit()
                    or len(length) > 8
                    or b"transfer-encoding" in headers
                ):
                    return await error(411, "请求需提供长度")(scope, receive, send)
                if int(length) > 65536:
                    return await error(413, "请求超过 64 KiB")(scope, receive, send)
            if origin and origin not in (
                b"http://" + headers.get(b"host", b""),
                b"https://" + headers.get(b"host", b""),
            ):
                return await error(403, "仅接受同源操作")(scope, receive, send)
            if scope["path"].rstrip("/") == "/api/data/import":
                length = headers.get(b"content-length", b"")
                if (
                    not length.isdigit()
                    or len(length) > 15
                    or b"transfer-encoding" in headers
                ):
                    return await error(411, "上传需提供 Content-Length")(
                        scope, receive, send
                    )
                if int(length) > cfg.MAX_UPLOAD_BYTES:
                    return await error(413, "请求体超过上传限制，请改用本机文件采集")(
                        scope, receive, send
                    )
                original = receive
                count = 0

                async def limited():
                    nonlocal count
                    event = await original()
                    count += len(event.get("body", b""))
                    if count > cfg.MAX_UPLOAD_BYTES:
                        raise HTTPException(413, "上传超限")
                    return event

                receive = limited
        await self.app(scope, receive, send)


def create_app(settings=None):
    settings = settings or cfg.Settings.env()
    installation = Installation(settings)
    workbench = None
    mode = os.getenv("NGX_AGENT_WEB", "off")
    if mode != "off":
        try:
            from .routers.diagnostics import Workbench

            workbench = Workbench(settings, mode)
        except (ImportError, ValueError):
            logging.getLogger(__name__).warning("智能诊断未启用，请检查可选依赖和配置")

    def begin(state):
        state.watch.start()
        state.monitor.start()
        state.cleanup.start()

    @asynccontextmanager
    async def lifespan(app):
        with instance_lock(settings.db):
            installation.start()
            async with running(app):
                yield

    @asynccontextmanager
    async def running(app):
        db = app.state.db = Database(settings)
        watch = app.state.watch = WatchGroup(db)
        monitor = app.state.monitor = Monitor(db)
        cleanup = app.state.cleanup = Retention(db)
        app.state.cache = Cache()
        try:
            if db.dataset == "demo" and cfg.DEFAULT_LOG_FILE.exists():
                with db.read() as c:
                    first = c.execute(
                        "select state from sources where dataset_id='demo' order by id limit 1"
                    ).fetchone()
                if not first or first[0] != "complete":
                    with cfg.DEFAULT_LOG_FILE.open("rb") as f:
                        CSVImporter(db).import_file(f)
            if not installation.pending:
                begin(app.state)
            yield
        finally:
            if workbench:
                await workbench.close()
            cleanup.stop()
            monitor.stop()
            watch.stop()
            db.close()

    app = FastAPI(
        title=cfg.NAME,
        version=cfg.VERSION,
        description=cfg.DESCRIPTION,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
    )
    app.add_middleware(UploadGuard)
    app.add_middleware(Access, installation=installation)

    @app.get("/setup", include_in_schema=False)
    def setup(request: Request):
        offset = (
            int(settings.zone.utcoffset(None).total_seconds() / 60)
            if settings.zone
            else 0
        )
        return templates.TemplateResponse(
            request,
            "setup.html",
            {"fixed": installation.fixed, "offset": offset},
            headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"},
        )

    @app.post("/setup", include_in_schema=False)
    def enroll(form: Enrollment):
        created = installation.finish(form)
        begin(app.state)
        return {"created_at": created}

    app.include_router(operations.router)
    app.include_router(reports.router)
    app.include_router(settings_routes.router)
    for module in (dashboard, stats, pattern, performance, data, anomaly, logs):
        app.include_router(module.router)
    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

    @app.get("/", include_in_schema=False)
    @app.get("/anomaly", include_in_schema=False)
    @app.get("/performance", include_in_schema=False)
    @app.get("/logs", include_in_schema=False)
    @app.get("/operations", include_in_schema=False)
    @app.get("/reports", include_in_schema=False)
    def page(request: Request):
        name = request.url.path.strip("/") or "dashboard"
        return templates.TemplateResponse(
            request,
            name + ".html",
            {
                "page": name,
                "diagnostics": bool(workbench),
                "version": cfg.VERSION,
                "admin": request.state.role == "admin",
                "username": request.state.username,
                "demo": settings.dataset == "demo",
                "refresh": cfg.LIVE_REFRESH_SECONDS,
                "watch": bool(request.app.state.watch.files),
                "upload_limit": cfg.MAX_UPLOAD_BYTES // 1048576,
            },
        )

    if workbench:
        app.state.workbench = workbench
        app.include_router(workbench.router)
        app.add_api_route(
            "/diagnostics", page, methods=["GET"], include_in_schema=False
        )

    @app.get("/docs", include_in_schema=False)
    def docs():
        return get_swagger_ui_html(
            openapi_url="/openapi.json",
            title="AccessRill · API",
            swagger_js_url="/static/vendor/swagger/swagger-ui-bundle.js",
            swagger_css_url="/static/vendor/swagger/swagger-ui.css",
            swagger_favicon_url="/static/logo.svg",
            swagger_ui_parameters={"validatorUrl": None},
        )

    @app.exception_handler(HTTPException)
    async def http(request, exc):
        return error(
            exc.status_code,
            str(exc.detail)
            if exc.status_code in (403, 404, 413)
            else "请求格式或方法错误",
        )

    @app.exception_handler(RequestValidationError)
    @app.exception_handler(ValidationError)
    async def invalid(request, exc):
        return error(422, "参数无效，请检查时间范围、时区、粒度和数量")

    @app.exception_handler(ValueError)
    async def bad(request, exc):
        return error(
            422,
            str(exc) if str(exc) and not str(exc).isascii() else "输入数据无效",
            getattr(exc, "progress", None),
        )

    @app.exception_handler(Busy)
    async def busy(request, exc):
        return error(429, "任务正在执行，请稍后重试")

    @app.exception_handler(sqlite3.Error)
    @app.exception_handler(OSError)
    async def storage(request, exc):
        return error(
            503,
            "读写失败，请检查磁盘空间、权限和已提交进度",
            getattr(exc, "progress", None),
        )

    @app.exception_handler(Exception)
    async def unknown(request, exc):
        return error(500, "处理失败，请检查服务状态")

    return app


app = create_app()
