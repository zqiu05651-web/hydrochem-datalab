"""OS-owned local single-writer lock; closing/crashing releases it, not file deletion."""
from contextlib import contextmanager
import os
import time

from .errors import ProjectBusyError, ValidationError


@contextmanager
def project_lock(path, *, timeout=1.0):
    if not 0 <= timeout <= 30:
        raise ValidationError("项目锁等待时间必须为 0–30 秒")
    with path.open("a+b") as handle:
        if os.fstat(handle.fileno()).st_size == 0:
            handle.write(b"0")
            handle.flush()
        deadline = time.monotonic() + timeout
        while True:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise ProjectBusyError("另一个操作正占用该项目，请稍后重试；不要删除锁文件。") from exc
                time.sleep(0.05)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
