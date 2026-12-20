from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ..access import require_admin
from ..formats import Template
from ..log_parser import LogParser, mask
from ..services.stats import iso
from .deps import ok

router = APIRouter(
    prefix="/api/settings", tags=["采集设置"], dependencies=[Depends(require_admin)]
)


class NewFile(BaseModel):
    name: str = Field(min_length=1, max_length=48)
    file: str = Field(min_length=1, max_length=140)
    fmt: str = Field(
        pattern="^(auto|common|combined|combined_time|csv|json|custom:[0-9]{1,18})$"
    )


class Pause(BaseModel):
    source: str = Field(pattern="^[0-9a-f]{64}$")
    paused: bool


@router.get("/files")
def files(request: Request):
    group = request.app.state.watch
    return ok({"enabled": bool(group.root), "choices": group.choices()})


@router.post("/files")
def add(request: Request, data: NewFile):
    return ok(request.app.state.watch.add(data.name.strip(), data.file, data.fmt))


@router.post("/files/preview")
def preview_file(request: Request, data: NewFile):
    state = request.app.state
    group = state.watch
    if data.file not in group.choices():
        raise ValueError("文件不可用")
    parser = LogParser(data.fmt, state.db.settings.zone, state.db)
    try:
        with (group.root / data.file).open("rb") as f:
            line = f.readline(65537)
            if not line or len(line) > 65536:
                raise ValueError
            text = line.decode("utf-8-sig").rstrip("\r\n")
            if parser.identify(text):
                line = f.readline(65537)
                if len(line) > 65536:
                    raise ValueError
                text = line.decode("utf-8-sig").rstrip("\r\n")
            row = parser.parse(text)
        return ok(
            {"time": iso(row[0]), "method": row[2], "path": row[3], "status": row[5]}
        )
    except (ValueError, TypeError, OSError, OverflowError, StopIteration):
        raise ValueError("首条日志不可读，请检查格式、时区或文件权限") from None


@router.post("/pause")
def pause(request: Request, data: Pause):
    return ok(request.app.state.watch.pause(data.source, data.paused))


class Sample(BaseModel):
    pattern: str = Field(min_length=1, max_length=2048)
    sample: str = Field(min_length=1, max_length=8192)
    name: str = Field(default="", max_length=48)


def preview(data):
    try:
        if "\n" in data.sample.strip() or "\r" in data.sample.strip():
            raise ValueError
        parser = LogParser("json")
        parser.template = Template(data.pattern)
        row = parser.parse(data.sample.strip())
        return {
            "time": iso(row[0]),
            "ip": mask(row[1]),
            "method": row[2],
            "path": row[3],
            "status": row[5],
            "ms": row[6],
            "bytes": row[7],
        }
    except (TypeError, KeyError, ValueError, OverflowError, OSError):
        raise ValueError("样本与模板不匹配，请检查变量、分隔符、时区及状态码") from None


@router.post("/preview")
def check(data: Sample):
    return ok(preview(data))


@router.post("/formats")
def save_template(request: Request, data: Sample):
    db = request.app.state.db
    preview(data)
    name = data.name.strip()
    if not name:
        raise ValueError("请填写模板名称")

    def save(c):
        if (
            c.execute(
                "select count(*) from formats where dataset=?", (db.dataset,)
            ).fetchone()[0]
            >= 64
        ):
            raise ValueError("每个数据集最多保存 64 个模板")
        result = c.execute(
            "insert or ignore into formats(dataset,name,pattern) values(?,?,?)",
            (db.dataset, name, data.pattern),
        )
        if not result.rowcount:
            raise ValueError("模板名称已存在")
        return "custom:" + str(result.lastrowid)

    return ok(db.write(save))


@router.get("/formats")
def list_formats(request: Request):
    db = request.app.state.db
    with db.read() as c:
        return ok(
            [
                {"fmt": f"custom:{i}", "name": name}
                for i, name in c.execute(
                    "select id,name from formats where dataset=? order by id",
                    (db.dataset,),
                )
            ]
        )
