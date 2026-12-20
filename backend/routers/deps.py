from collections import OrderedDict
from contextlib import contextmanager
from threading import Lock
from time import monotonic
from typing import Annotated

from fastapi import Query, Request

from .. import config as cfg
from ..database import Busy
from ..models import Window
from ..services.stats import StatsService

Range = Annotated[Window, Query()]
Limit = Annotated[int, Query(ge=1, le=100)]


def ok(data):
    return {"code": 200, "message": "success", "data": data}


@contextmanager
def exclusive(db):
    if not db.heavy.acquire(False):
        raise Busy()
    try:
        yield
    finally:
        db.heavy.release()


class Cache:
    def __init__(self):
        self.items = OrderedDict()
        self.lock = Lock()

    def run(self, key, fn):
        with self.lock:
            found = self.items.get(key)
            if found and monotonic() - found[0] < cfg.CACHE_TTL_SECONDS:
                return found[1]
        value = fn()
        with self.lock:
            self.items[key] = monotonic(), value
            while len(self.items) > cfg.CACHE_MAX_ENTRIES:
                self.items.popitem(last=False)
        return value


def query(req: Request, q: Window, fn, heavy=False):
    app = req.app.state
    db = app.db

    def fetch():
        def run():
            with db.read() as c:
                return ok(fn(StatsService(c, db, q)))

        if heavy:
            with exclusive(db):
                return run()
        return run()

    if not cfg.CACHE_MAX_ENTRIES or not q.end_time:
        return fetch()
    return app.cache.run(
        (db.dataset, db.version, req.url.path, str(req.query_params)), fetch
    )
