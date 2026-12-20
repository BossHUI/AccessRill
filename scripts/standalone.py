"""Use an isolated Windows build environment with production dependencies."""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / "VERSION").read_text().strip()


def build(out):
    dest = out / f"AccessRill-{VERSION}-Windows-x64.zip"
    if dest.exists():
        raise FileExistsError(dest)
    import tempfile

    with tempfile.TemporaryDirectory(dir=out) as tmp:
        work = Path(tmp)
        args = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--onedir",
            "--noupx",
            "--clean",
            "--log-level",
            "WARN",
            "--name",
            "AccessRill",
            "--paths",
            str(ROOT),
            "--distpath",
            tmp,
            "--workpath",
            str(work / "build"),
            "--specpath",
            tmp,
            "--collect-submodules",
            "uvicorn",
        ]
        for name in ["frontend", "test_log1.csv", "VERSION"]:
            args.extend(
                [
                    "--add-data",
                    str(ROOT / name)
                    + os.pathsep
                    + ("frontend" if name == "frontend" else "."),
                ]
            )
        subprocess.run([*args, str(ROOT / "scripts/desktop.py")], check=True, cwd=ROOT)
        bundle = work / "AccessRill"
        for f in ("LICENSE", "NOTICE.md", "VERSION", "README.md", "README_EN.md"):
            shutil.copy2(ROOT / f, bundle / f)
        (bundle / "docs").mkdir()
        for name in (
            "API.md",
            "DEPLOY.md",
            "OPERATIONS.md",
            "RELEASE.md",
            "overview.png",
            "logs.png",
            "reports.png",
            "operations.png",
        ):
            shutil.copy2(ROOT / "docs" / name, bundle / "docs" / name)
        licenses = bundle / "licenses"
        licenses.mkdir()
        shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", licenses / "Python.txt")
        for info in (Path(sys.prefix) / "Lib/site-packages").glob("*.dist-info"):
            for f in info.rglob("*"):
                if f.is_file() and (
                    f.name.lower().startswith(("license", "copying", "notice"))
                    or "licenses" in f.parts
                ):
                    target = licenses / info.name / f.relative_to(info)
                    target.parent.mkdir(exist_ok=True, parents=True)
                    shutil.copyfile(f, target)
        with ZipFile(dest, "x", compression=ZIP_DEFLATED) as z:
            for f in sorted(bundle.rglob("*")):
                if f.is_file():
                    z.write(f, f.relative_to(work))
    print(dest)


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, default=ROOT / "dist")
    out = p.parse_args().out.resolve()
    out.mkdir(exist_ok=True, parents=True)
    build(out)
