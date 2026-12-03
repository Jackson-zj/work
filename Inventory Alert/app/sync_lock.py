from __future__ import annotations

from contextlib import contextmanager
import msvcrt
from pathlib import Path
from typing import Iterator


class SyncAlreadyRunning(RuntimeError):
    pass


@contextmanager
def exclusive_sync_lock(path: Path) -> Iterator[None]:
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = path.open("a+b")
    try:
        if path.stat().st_size == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise SyncAlreadyRunning(
                "sales plan sync lock is already held"
            ) from exc
        try:
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        stream.close()
