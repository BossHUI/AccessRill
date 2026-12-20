from fastapi import APIRouter, Request

from ..services.performance import PerformanceService
from .deps import Range, query

router = APIRouter(prefix="/api/performance", tags=["性能"])


@router.get("/summary")
def summary(request: Request, q: Range):
    return query(request, q, lambda s: PerformanceService(s).summary(), True)


@router.get("/response-time")
def response_time(request: Request, q: Range):
    return query(request, q, lambda s: PerformanceService(s).response(), True)


@router.get("/status-codes")
def codes(request: Request, q: Range):
    return query(request, q, lambda s: s.codes())


@router.get("/error-rate")
def errors(request: Request, q: Range):
    return query(request, q, lambda s: PerformanceService(s).errors())


@router.get("/bandwidth")
def bandwidth(request: Request, q: Range):
    return query(request, q, lambda s: PerformanceService(s).bandwidth())
