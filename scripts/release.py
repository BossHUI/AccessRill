"""Prepare the downloadable artifacts locally or in CI without uploading them."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile

from package_windows import ROOT, VERSION, build


def prepare(out, tag, repo, digest):
    if tag != "v" + VERSION or not re.fullmatch(
        r"v[0-9]+\.[0-9]+\.[0-9]+-beta\.[0-9]+", tag
    ):
        raise ValueError("预发布标签与 VERSION 不符")
    if not re.fullmatch(r"[a-zA-Z0-9.-]+/AccessRill", repo, re.I):
        raise ValueError("仓库名称无效")
    if digest and not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
        raise ValueError("镜像摘要无效")
    out = out.resolve()
    out.mkdir(exist_ok=True, parents=True)
    if (out / "SHA256SUMS.txt").exists():
        raise FileExistsError("输出目录已有发布清单，请选择新目录")
    top = "AccessRill-" + VERSION + "-"
    zips = [
        out / (top + name + ".zip") for name in ("Windows-x64", "Windows-x64-Python314")
    ]
    if not all(p.is_file() for p in zips):
        raise ValueError("请先生成两种 Windows 安装包")
    build(out, False)
    zips.append(out / (top + "Source.zip"))
    for p in zips:
        with ZipFile(p) as z:
            if (
                z.testzip() is not None
                or z.read("AccessRill/VERSION").decode().strip() != VERSION
            ):
                raise ValueError("版本或压缩包校验错误")
            for n in z.namelist():
                parts = n.split("/")
                if any(
                    part
                    in {
                        "assessment",
                        "tests",
                        "example",
                        "examples",
                        "PLAN.md",
                        "test_logs.csv",
                        "test_log.csv",
                        "ACCEPTANCE.md",
                    }
                    for part in parts[:2]
                ):
                    raise ValueError("包含开发材料")
                if n.endswith(
                    (
                        ".log",
                        ".key",
                        ".db",
                        ".db-wal",
                        ".db-shm",
                        "/users.json",
                        "/.env",
                        ".setup-token",
                        ".installation.json",
                    )
                ):
                    raise ValueError("包含私有运行文件")
            prefix = "AccessRill/_internal/" if p == zips[0] else "AccessRill/"
            if (
                z.read(prefix + "test_log1.csv")
                != (ROOT / "test_log1.csv").read_bytes()
            ):
                raise ValueError("发布样本不一致")
    image = "ghcr.io/" + repo.lower()
    ref = image + ("@" + digest if digest else ":" + VERSION)
    cfg = (
        (ROOT / "compose.yaml")
        .read_text()
        .replace("    build: .\n", "")
        .replace("    image: accessrill:local", "    image: " + ref)
        .replace("    pull_policy: never\n", "")
    )
    if "build:" in cfg or ref not in cfg:
        raise ValueError("发行版 Compose 模板错误")
    (out / "compose.yaml").write_text(cfg, encoding="utf-8")
    shutil.copyfile(ROOT / ".env.example", out / "default.env.example")
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    info = {
        "tag": tag,
        "created_at": stamp,
        "revision": commit,
        "image": ref,
        "digest": digest,
        "mode": "ci" if digest else "local-dry-run",
    }
    (out / "build.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    notes = f"""# AccessRill {tag}

候选包生成时间为 {stamp}，对应提交 `{commit}`。

- Windows-x64 包解压后运行 AccessRill.exe，默认仅监听本机。Python314 离线包需要预装 Windows x64 CPython 3.14。
- 容器镜像 `{ref}`。使用附件 compose.yaml 和 `docker compose up -d`。初始化前请阅读[安装说明](https://github.com/{repo}/blob/{tag}/docs/RELEASE.md)。
- 首次升级前备份数据库和安装配置。库结构版本为 3，回退时恢复升级前副本。
- 按 SHA256SUMS.txt 校验附件。预发布仅面向单机使用，暂未验证 ARM 和大规模并发。Windows 程序未签名。

[变更记录](https://github.com/{repo}/blob/{tag}/CHANGELOG.md) · [反馈](https://github.com/{repo}/issues)
"""
    tarball = out / (top + "linux-amd64.tar.gz")
    if digest:
        if not tarball.is_file():
            raise FileNotFoundError(tarball)
        offline = cfg.replace(
            "    image: " + ref,
            "    image: " + image + ":" + VERSION + "\n    pull_policy: never",
        )
        (out / "compose.offline.yaml").write_text(offline, encoding="utf-8")
        notes += f"\n无需登录镜像仓库即可部署 Linux amd64 版。下载 `{tarball.name}` 和 `compose.offline.yaml`，执行 `docker load -i {tarball.name}`，再执行 `docker compose -f compose.offline.yaml up -d`。\n"
    else:
        notes += "\n本地演练包，未验证镜像拉取。\n"
    (out / "RELEASE_NOTES.md").write_text(notes, encoding="utf-8")
    assets = zips + [
        out / n
        for n in (
            "compose.yaml",
            "default.env.example",
            "build.json",
            "RELEASE_NOTES.md",
        )
    ]
    if digest:
        assets.extend([out / "compose.offline.yaml", tarball])
    lines = []
    for path in assets:
        with path.open("rb") as f:
            lines.append(
                hashlib.file_digest(f, "sha256").hexdigest() + "  " + path.name
            )
    (out / "SHA256SUMS.txt").write_bytes(("\n".join(lines) + "\n").encode())
    print(json.dumps(info))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, default=ROOT / "dist")
    p.add_argument("--tag", default="v" + VERSION)
    p.add_argument("--repo", default="BossHUI/AccessRill")
    p.add_argument("--digest")
    a = p.parse_args()
    prepare(a.out, a.tag, a.repo, a.digest)
