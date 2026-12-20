from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile

from ..access import require_admin
from ..collectors.csv_importer import CSVImporter
from ..services.stats import iso
from .deps import ok

router = APIRouter(prefix="/api/data", tags=["数据"])


@router.post("/import")
def upload(
    request: Request,
    file: list[UploadFile],
    fmt: Annotated[
        str, Query(pattern="^(auto|combined_time|custom:[0-9]{1,18})$")
    ] = "auto",
):
    if len(file) != 1:
        raise HTTPException(422)
    return ok(CSVImporter(request.app.state.db).import_file(file[0].file, fmt=fmt))


@router.get("/sources")
def sources(request: Request):
    db = request.app.state.db
    names = {w.key: w.name for w in request.app.state.watch.files}
    with db.read() as c:
        rows = c.execute(
            """select source_key,min(id) as id,sum(imported) as imported
            from sources where dataset_id=? group by source_key order by id desc""",
            (db.dataset,),
        )
        return ok(
            [
                {
                    "id": i,
                    "name": names.get(
                        key,
                        ("历史监听" if key.startswith("tail:") else "导入文件")
                        + f" #{i}",
                    ),
                    "imported": n,
                }
                for key, i, n in rows
            ]
        )


@router.get("/audit", dependencies=[Depends(require_admin)])
def audit(request: Request):
    db = request.app.state.db
    with db.read() as c:
        return ok(
            [
                dict(row)
                for row in c.execute(
                    "select at,username,action,status from audit where dataset_id=? order by id desc limit 100",
                    (db.dataset,),
                )
            ]
        )


@router.get("/status")
def status(request: Request):
    db = request.app.state.db
    with db.read() as c:
        sources = c.execute(
            """select id,generation,format,timezone,bytes_kind,next_offset,imported,
          skipped,errors,state,updated_at from sources where dataset_id=? order by id desc limit 20""",
            (db.dataset,),
        )
        n = c.execute(
            "select coalesce(sum(imported-coalesce(removed,0)),0) from sources left join retention on sources.id=source_id where dataset_id=?",
            (db.dataset,),
        ).fetchone()[0]
        latest = c.execute(
            "select timestamp from logs indexed by time_idx where source_id in (select id from sources where dataset_id=?) order by timestamp desc limit 1",
            (db.dataset,),
        ).fetchone()
        return ok(
            {
                "dataset": db.dataset,
                "total": n,
                "latest": iso(latest[0]) if latest else None,
                "importing": db.importing.locked(),
                "sources": [dict(r) for r in sources],
                "watch": request.app.state.watch.get_stats(),
            }
        )
