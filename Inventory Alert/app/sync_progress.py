from __future__ import annotations

import itertools
import logging
import sys
import threading
import time
from contextlib import contextmanager
from typing import Iterator, TextIO


class SyncProgress:
    def __init__(
        self,
        logger: logging.Logger,
        *,
        stream: TextIO | None = None,
        interactive: bool | None = None,
        clock=time.monotonic,
        refresh_interval: float = 0.2,
    ):
        self.logger = logger
        self.stream = stream or sys.stderr
        self.interactive = (
            self.stream.isatty() if interactive is None else interactive
        )
        self.clock = clock
        self.refresh_interval = refresh_interval
        self.started_at = clock()
        self._stage_name: str | None = None
        self._stage_started_at = 0.0
        self._stop_event = threading.Event()
        self._render_thread: threading.Thread | None = None

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        started_at = self.clock()
        self._stage_name = name
        self._stage_started_at = started_at
        self.logger.info("开始：%s", name)
        self._start_rendering()
        try:
            yield
        except BaseException:
            elapsed = self.clock() - started_at
            self._stop_rendering()
            self._write_final(f"✗ 失败：{name}（耗时 {elapsed:.1f} 秒）")
            self.logger.error("失败：%s（耗时 %.1f 秒）", name, elapsed)
            raise
        else:
            elapsed = self.clock() - started_at
            self._stop_rendering()
            self._write_final(f"✓ 完成：{name}（耗时 {elapsed:.1f} 秒）")
            self.logger.info("完成：%s（耗时 %.1f 秒）", name, elapsed)
        finally:
            self._stage_name = None

    def finish(self) -> None:
        elapsed = self.clock() - self.started_at
        message = f"同步完成（总耗时 {elapsed:.1f} 秒）"
        if self.interactive:
            self.stream.write(f"{message}\n")
            self.stream.flush()
        self.logger.info(message)

    def _start_rendering(self) -> None:
        if not self.interactive:
            return
        self._stop_event.clear()
        self._render_thread = threading.Thread(
            target=self._render_loop,
            name="sales-plan-sync-progress",
            daemon=True,
        )
        self._render_thread.start()

    def _stop_rendering(self) -> None:
        if self._render_thread is None:
            return
        self._stop_event.set()
        self._render_thread.join()
        self._render_thread = None

    def _render_loop(self) -> None:
        for marker in itertools.cycle("|/-\\"):
            if self._stop_event.is_set():
                return
            elapsed = self.clock() - self._stage_started_at
            self.stream.write(
                f"\r{marker} {self._stage_name}（已等待 {elapsed:.1f} 秒）"
            )
            self.stream.flush()
            self._stop_event.wait(self.refresh_interval)

    def _write_final(self, message: str) -> None:
        if not self.interactive:
            return
        self.stream.write(f"\r{message}\n")
        self.stream.flush()
