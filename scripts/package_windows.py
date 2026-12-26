"""Build the Windows CPython 3.14 offline release from the local wheelhouse."""

import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / "VERSION").read_text().strip()
FILES = [
    "LICENSE",
    "NOTICE.md",
    "VERSION",
    "README_EN.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    ".env.example",
    ".gitattributes",
    ".dockerignore",
    ".gitignore",
    "Dockerfile",
    "compose.yaml",
    "README.md",
    "requirements.txt",
    "requirements-agent.txt",
    "requirements-mcp.txt",
    "test_log1.csv",
    "setup.cmd",
    "start.cmd",
    "start.sh",
    "scripts/desktop.py",
    "scripts/package_windows.py",
    "scripts/standalone.py",
    "scripts/release.py",
    "docs/API.md",
    "docs/DEPLOY.md",
    "docs/OPERATIONS.md",
    "docs/RELEASE.md",
    "docs/AGENT.md",
    "docs/MCP.md",
]
PATTERNS = [
    "backend/**/*.py",
    "frontend/templates/*.html",
    "frontend/static/css/*.css",
    "frontend/static/js/*.js",
    "frontend/static/logo.svg",
    "frontend/static/vendor/**/*",
    "skills/**/*.md",
    "docs/overview.png",
    "docs/demo.gif",
    "docs/logs.png",
    "docs/operations.png",
    "docs/reports.png",
    ".tools/wheels/*.whl",
]


def build(out, offline=True):
    out.mkdir(exist_ok=True, parents=True)
    name = "Windows-x64-Python314" if offline else "Source"
    target = out / f"AccessRill-{VERSION}-{name}.zip"
    files = {ROOT / p for p in FILES}
    for pattern in PATTERNS:
        if not offline and pattern.endswith(".whl"):
            continue
        found = {p for p in ROOT.glob(pattern) if p.is_file()}
        if not found:
            raise FileNotFoundError(pattern)
        files.update(found)
    with ZipFile(target, "x", compression=ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(files):
            if path.name in ("users.json", ".env") or path.suffix in (
                ".db",
                ".log",
                ".pem",
                ".key",
            ):
                raise ValueError(path)
            if not path.resolve().is_relative_to(ROOT) or path.is_symlink():
                raise ValueError("发布文件不允许链接到其他路径")
            archive.write(path, "AccessRill/" + path.relative_to(ROOT).as_posix())
    with ZipFile(target) as check:
        if check.testzip() is not None:
            raise RuntimeError("压缩包校验失败")
    print(target.name, len(files), target.stat().st_size)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    parser.add_argument("--source", action="store_true")
    args = parser.parse_args()
    build(args.out, not args.source)
