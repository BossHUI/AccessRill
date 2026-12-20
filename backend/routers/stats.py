from typing import Annotated

from fastapi import APIRouter, Depends, Request

from ..models import Window
from .deps import Limit, Range, query

WindowDep = Annotated[Window, Depends()]
router = APIRouter(prefix="/api/stats", tags=["统计"])


@router.get("/traffic")
def traffic(request: Request, q: Range):
    return query(request, q, lambda s: s.get_traffic_overview())


@router.get("/time-distribution")
def distribution(request: Request, q: Range):
    return query(request, q, lambda s: s.get_time_distribution())


@router.get("/top-urls")
def urls(request: Request, q: WindowDep, limit: Limit = 20):
    return query(request, q, lambda s: s.get_top_urls(limit))


@router.get("/top-ips")
def ips(request: Request, q: WindowDep, limit: Limit = 20):
    return query(request, q, lambda s: s.get_top_ips(limit))


@router.get("/methods")
def methods(request: Request, q: Range):
    return query(request, q, lambda s: s.methods())


@router.get("/sources")
def sources(request: Request, q: Range):
    return query(request, q, lambda s: s.sources())
