"""First administrator enrollment for a new, explicitly opted-in data volume."""

import json
import os
import secrets
import tempfile
from datetime import UTC, datetime, timedelta, timezone
from threading import Lock
from time import monotonic

from fastapi import HTTPException
from pydantic import BaseModel, Field, SecretStr

from .users import account, load_users, validate_users


class Enrollment(BaseModel):
    token: SecretStr
    name: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,40}$")
    password: SecretStr = Field(min_length=12, max_length=256)
    offset: int = Field(ge=-720, le=840)


def atomic(path, content):
    with tempfile.NamedTemporaryFile(
        "w", dir=path.parent, encoding="utf-8", delete=False
    ) as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


class Installation:
    def __init__(self, settings):
        self.settings = settings
        self.file = settings.db.with_suffix(settings.db.suffix + ".installation.json")
        self.token_file = settings.db.with_suffix(settings.db.suffix + ".setup-token")
        self.lock = Lock()
        self.pending = False
        self.users = None
        self.fixed = settings.zone is not None

    def start(self):
        s = self.settings
        if s.users is not None:
            self.users = load_users(s.users)
            return
        if self.file.exists():
            state = json.loads(self.file.read_text(encoding="utf-8"))
            if state.get("pending") is not True:
                self.users = validate_users(state["users"])
                if not self.fixed:
                    s.zone = timezone(timedelta(minutes=state["offset"]))
                self.token_file.unlink(missing_ok=True)
                return
            if not s.setup:
                raise RuntimeError("初始化未完成，请恢复 NGX_SETUP=1")
        elif s.setup:
            if s.db.exists():
                raise RuntimeError(
                    "已有数据库缺少账号配置，请恢复配置或指定 NGX_USERS_FILE"
                )
            atomic(self.file, json.dumps({"pending": True}))
        else:
            return
        self.pending = True
        self.token = secrets.token_urlsafe(32)
        self.deadline = monotonic() + 900
        atomic(self.token_file, self.token + "\n")

    def finish(self, form):
        with self.lock:
            if not self.pending:
                raise HTTPException(404, "初始化已关闭")
            if monotonic() >= self.deadline or not secrets.compare_digest(
                self.token.encode(), form.token.get_secret_value().encode()
            ):
                raise HTTPException(403, "初始化凭据无效或过期，请核对凭据或重启服务")
            s = self.settings
            minutes = (
                int(s.zone.utcoffset(None).total_seconds() / 60)
                if self.fixed
                else form.offset
            )
            users = {form.name: account("admin", form.password.get_secret_value())}
            state = {
                "users": users,
                "offset": minutes,
                "created_at": datetime.now(UTC).isoformat(),
            }
            atomic(self.file, json.dumps(state))
            self.users = users
            s.zone = timezone(timedelta(minutes=minutes))
            self.token = ""
            self.pending = False
            self.token_file.unlink(missing_ok=True)
            return state["created_at"]
