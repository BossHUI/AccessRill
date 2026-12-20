from fastapi import APIRouter, Request

from ..services import pattern
from .deps import Range, query

router = APIRouter(prefix="/api/pattern", tags=["模式"])


@router.get("/peaks")
def peaks(request: Request, q: Range):
    return query(request, q, pattern.peaks)


@router.get("/hotspots")
def hotspots(request: Request, q: Range):
    return query(request, q, pattern.hotspots)
