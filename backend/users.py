"""Local account file. Changes take effect after a process restart."""

import argparse
import getpass
import hashlib
import json
import os
import re
import secrets
import tempfile
from pathlib import Path

NAME = re.compile(r"[A-Za-z0-9_.-]{1,40}")
ROLES = ("admin", "viewer")


def derive(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password, salt, 600_000)


def account(role, password):
    if role not in ROLES or not 12 <= len(password) <= 256:
        raise ValueError("角色无效或口令不在 12–256 个字符范围")
    salt = secrets.token_bytes(16)
    return {
        "role": role,
        "salt": salt.hex(),
        "pbkdf2_sha256": derive(password.encode(), salt).hex(),
    }


def load_users(path):
    users = json.loads(path.read_text(encoding="utf-8-sig"))
    return validate_users(users)


def validate_users(users):
    if not isinstance(users, dict) or not users:
        raise ValueError("账号文件不能为空")
    for name, u in users.items():
        if (
            not NAME.fullmatch(name)
            or not isinstance(u, dict)
            or u.get("role") not in ROLES
            or not re.fullmatch("[0-9a-f]{32}", u.get("salt", ""))
            or not re.fullmatch("[0-9a-f]{64}", u.get("pbkdf2_sha256", ""))
        ):
            raise ValueError("账号文件格式无效")
    return users


def main():
    parser = argparse.ArgumentParser(
        description="新增账号或重置口令和角色，完成后重启服务"
    )
    parser.add_argument("file", type=Path)
    parser.add_argument("name")
    parser.add_argument("role", choices=ROLES)
    args = parser.parse_args()
    if not NAME.fullmatch(args.name):
        parser.error("账号名限 1–40 个字母、数字、点、下划线或短横线")
    users = load_users(args.file) if args.file.exists() else {}
    password = getpass.getpass("新口令（至少 12 个字符）: ")
    if password != getpass.getpass("再次输入: "):
        parser.error("口令不一致")
    users[args.name] = account(args.role, password)
    args.file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", dir=args.file.parent, delete=False, encoding="utf-8"
    ) as tmp:
        json.dump(users, tmp, indent=2)
    os.replace(tmp.name, args.file)
    print("账号文件已更新，重启服务生效")


if __name__ == "__main__":
    main()
