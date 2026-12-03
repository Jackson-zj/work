from __future__ import annotations

import io
import logging
import time

import pytest


class FakeClock:
    def __init__(self, *values: float):
        self._values = iter(values)

    def __call__(self) -> float:
        return next(self._values)


def test_non_interactive_progress_logs_stage_and_total_elapsed(caplog):
    from app.sync_progress import SyncProgress

    caplog.set_level(logging.INFO, logger="test.sync_progress")
    progress = SyncProgress(
        logging.getLogger("test.sync_progress"),
        interactive=False,
        clock=FakeClock(10.0, 12.0, 14.5, 15.0),
    )

    with progress.stage("校验 Excel"):
        pass
    progress.finish()

    assert "开始：校验 Excel" in caplog.text
    assert "完成：校验 Excel（耗时 2.5 秒）" in caplog.text
    assert "同步完成（总耗时 5.0 秒）" in caplog.text


def test_failed_stage_logs_failure_and_stops_cleanly(caplog):
    from app.sync_progress import SyncProgress

    caplog.set_level(logging.INFO, logger="test.sync_progress.failure")
    progress = SyncProgress(
        logging.getLogger("test.sync_progress.failure"),
        interactive=False,
        clock=FakeClock(20.0, 21.0, 22.25),
    )

    with pytest.raises(RuntimeError, match="download failed"):
        with progress.stage("等待下载"):
            raise RuntimeError("download failed")

    assert "失败：等待下载（耗时 1.2 秒）" in caplog.text


def test_interactive_progress_renders_spinner_stage_and_elapsed_time():
    from app.sync_progress import SyncProgress

    stream = io.StringIO()
    progress = SyncProgress(
        logging.getLogger("test.sync_progress.interactive"),
        stream=stream,
        interactive=True,
        refresh_interval=0.01,
    )

    with progress.stage("等待下载"):
        time.sleep(0.03)
    progress.finish()

    output = stream.getvalue()
    assert "\r" in output
    assert "等待下载" in output
    assert "耗时" in output
    assert "✓" in output
    assert "同步完成" in output
