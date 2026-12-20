import os
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def instance_lock(db):
    path = Path(str(db.resolve()) + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Closing the descriptor releases the lock even on process exit.
    with path.open("a+b") as f:
        try:
            if os.name == "nt":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("数据库使用中，请先停止其他实例或维护任务") from exc
        yield
