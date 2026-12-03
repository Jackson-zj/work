from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from datetime import UTC, datetime


NOW = datetime(2026, 7, 24, 0, 40, tzinfo=UTC)


class SyncService:
    def __init__(self, fail_on_call=None):
        self.fail_on_call = fail_on_call
        self.calls = []

    def __call__(
        self,
        downloader,
        destination,
        receipt,
        now,
        source_url,
        progress=None,
        validator=None,
    ):
        self.calls.append(
            (
                downloader,
                destination,
                receipt,
                now,
                source_url,
                progress,
                validator,
            )
        )
        if len(self.calls) == self.fail_on_call:
            raise RuntimeError("sync failed")


def test_run_sync_passes_settings_to_sync_service(tmp_path):
    from app.config import Settings
    from app.sync_sales_plan import run_sync

    config = Settings(
        "https://example.test", 1, "id", "secret", "hook",
        sales_plan_source="kdocs_browser",
        sales_plan_file_path=tmp_path / "plan.xlsx",
        sales_plan_sync_receipt_path=tmp_path / "sync.json",
        kdocs_share_url="https://www.kdocs.cn/l/source",
        department1_sales_plan_file_path=tmp_path / "department1.xlsx",
        department1_sales_plan_sync_receipt_path=(
            tmp_path / "department1-sync.json"
        ),
        department1_kdocs_share_url=(
            "https://www.kdocs.cn/l/department1"
        ),
    )
    service = SyncService()
    downloader = object()
    progress = object()

    result = run_sync(
        config,
        NOW,
        downloader=downloader,
        sync_service=service,
        progress=progress,
    )

    assert result is True
    assert [call[:6] for call in service.calls] == [
        (
            downloader,
            config.sales_plan_file_path,
            config.sales_plan_sync_receipt_path,
            NOW,
            config.kdocs_share_url,
            progress,
        ),
        (
            downloader,
            config.department1_sales_plan_file_path,
            config.department1_sales_plan_sync_receipt_path,
            NOW,
            config.department1_kdocs_share_url,
            progress,
        ),
    ]
    assert callable(service.calls[0][6])
    assert callable(service.calls[1][6])


def test_run_sync_returns_false_for_failure(tmp_path):
    from app.config import Settings
    from app.sync_sales_plan import run_sync

    config = Settings(
        "https://example.test", 1, "id", "secret", "hook",
        sales_plan_source="kdocs_browser",
        sales_plan_file_path=tmp_path / "plan.xlsx",
        sales_plan_sync_receipt_path=tmp_path / "sync.json",
        kdocs_share_url="https://www.kdocs.cn/l/source",
        department1_sales_plan_file_path=tmp_path / "department1.xlsx",
        department1_sales_plan_sync_receipt_path=(
            tmp_path / "department1-sync.json"
        ),
        department1_kdocs_share_url=(
            "https://www.kdocs.cn/l/department1"
        ),
    )

    class AlwaysFail:
        def __init__(self):
            self.calls = 0

        def __call__(self, *_args, **_kwargs):
            from app.sales_plan_sync import SalesPlanSyncError

            self.calls += 1
            raise SalesPlanSyncError("sales plan download failed")

    service = AlwaysFail()

    assert run_sync(
        config,
        NOW,
        downloader=object(),
        sync_service=service,
        retry_sleep=lambda _seconds: None,
    ) is False
    assert service.calls == 3


def test_run_sync_retries_only_failed_target(tmp_path):
    from app.config import Settings
    from app.sales_plan_sync import SalesPlanSyncError
    from app.sync_sales_plan import run_sync

    config = Settings(
        "https://example.test", 1, "id", "secret", "hook",
        sales_plan_source="kdocs_browser",
        sales_plan_file_path=tmp_path / "plan.xlsx",
        sales_plan_sync_receipt_path=tmp_path / "sync.json",
        kdocs_share_url="https://www.kdocs.cn/l/source",
        department1_sales_plan_file_path=tmp_path / "department1.xlsx",
        department1_sales_plan_sync_receipt_path=(
            tmp_path / "department1-sync.json"
        ),
        department1_kdocs_share_url=(
            "https://www.kdocs.cn/l/department1"
        ),
    )
    calls = []

    def fail_department1_once(
        _downloader, destination, *_args, **_kwargs
    ):
        calls.append(destination)
        if destination == config.department1_sales_plan_file_path and (
            calls.count(destination) == 1
        ):
            raise SalesPlanSyncError("sales plan download failed")

    assert run_sync(
        config,
        NOW,
        downloader=object(),
        sync_service=fail_department1_once,
        retry_sleep=lambda _seconds: None,
    ) is True
    assert calls == [
        config.sales_plan_file_path,
        config.department1_sales_plan_file_path,
        config.department1_sales_plan_file_path,
    ]


def test_run_sync_does_not_retry_invalid_workbook(tmp_path):
    from app.config import Settings
    from app.sales_plan_sync import SalesPlanSyncError
    from app.sync_sales_plan import run_sync

    config = Settings(
        "https://example.test", 1, "id", "secret", "hook",
        sales_plan_source="kdocs_browser",
        sales_plan_file_path=tmp_path / "plan.xlsx",
        sales_plan_sync_receipt_path=tmp_path / "sync.json",
        kdocs_share_url="https://www.kdocs.cn/l/source",
        department1_sales_plan_file_path=tmp_path / "department1.xlsx",
        department1_sales_plan_sync_receipt_path=(
            tmp_path / "department1-sync.json"
        ),
        department1_kdocs_share_url=(
            "https://www.kdocs.cn/l/department1"
        ),
    )
    calls = []

    def invalid(*_args, **_kwargs):
        calls.append(1)
        raise SalesPlanSyncError("downloaded sales plan is invalid")

    assert run_sync(
        config,
        NOW,
        downloader=object(),
        sync_service=invalid,
        retry_sleep=lambda _seconds: None,
    ) is False
    assert calls == [1]


def test_run_sync_skips_target_with_valid_receipt_from_today(tmp_path):
    from app.config import Settings
    from app.sales_plan_freshness import write_sync_receipt
    from app.sync_sales_plan import run_sync

    plan = tmp_path / "plan.xlsx"
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "总表"
    sheet.append([None] * 4 + ["目标"])
    sheet.append(["自定义SKU", "ASIN", "运营", "产品中文名称", *range(1, 13)])
    book.save(plan)
    book.close()
    receipt = tmp_path / "sync.json"
    write_sync_receipt(receipt, plan, NOW, "source")
    config = Settings(
        "https://example.test", 1, "id", "secret", "hook",
        sales_plan_source="kdocs_browser",
        sales_plan_file_path=plan,
        sales_plan_sync_receipt_path=receipt,
        kdocs_share_url="https://www.kdocs.cn/l/source",
        department1_sales_plan_file_path=tmp_path / "department1.xlsx",
        department1_sales_plan_sync_receipt_path=(
            tmp_path / "department1-sync.json"
        ),
        department1_kdocs_share_url=(
            "https://www.kdocs.cn/l/department1"
        ),
    )
    service = SyncService()

    assert run_sync(
        config,
        NOW,
        downloader=object(),
        sync_service=service,
    ) is True
    assert [call[1] for call in service.calls] == [
        config.department1_sales_plan_file_path
    ]


def test_department1_validator_checks_de_and_uk_sources(tmp_path):
    from app.sync_sales_plan import validate_department1_sales_plan

    class Reader:
        def __init__(self):
            self.calls = []

        def load_source(self, path, source):
            self.calls.append((path, source))

    reader = Reader()
    path = tmp_path / "department1.xlsx"

    validate_department1_sales_plan(path, 2026, reader=reader)

    assert [
        (
            source.dataset_id,
            source.country,
            source.sheet_name,
            source.target_group,
            source.year,
            source.months,
        )
        for _, source in reader.calls
    ] == [
        (
            "department1_de",
            "DE",
            "派对DE",
            "预估单量-终版",
            2026,
            tuple(range(1, 13)),
        ),
        (
            "department1_de",
            "DE",
            "其他DE",
            "预估单量-终版",
            2026,
            tuple(range(1, 13)),
        ),
        (
            "department1_uk",
            "UK",
            "派对UK",
            "预估单量-终版",
            2026,
            tuple(range(1, 13)),
        ),
        (
            "department1_uk",
            "UK",
            "其他UK",
            "预估单量-终版",
            2026,
            tuple(range(1, 13)),
        ),
    ]
    assert [called_path for called_path, _ in reader.calls] == [path, path, path, path]


def test_configure_sync_logging_creates_rotating_utf8_log(tmp_path):
    from app.sync_sales_plan import configure_sync_logging

    log_path = tmp_path / "nested" / "sales_plan_sync.log"
    logger = configure_sync_logging(log_path, interactive=False)
    try:
        rotating = [
            handler
            for handler in logger.handlers
            if isinstance(handler, RotatingFileHandler)
        ]
        assert len(rotating) == 1
        assert rotating[0].baseFilename == str(log_path.resolve())
        assert rotating[0].maxBytes == 5 * 1024 * 1024
        assert rotating[0].backupCount == 5

        logger.info("阶段日志")
        rotating[0].flush()
        assert "阶段日志" in log_path.read_text(encoding="utf-8")
    finally:
        for handler in tuple(logger.handlers):
            handler.close()
            logger.removeHandler(handler)


def test_configure_sync_logging_does_not_duplicate_handlers(tmp_path):
    from app.sync_sales_plan import configure_sync_logging

    log_path = tmp_path / "sales_plan_sync.log"
    logger = configure_sync_logging(log_path, interactive=False)
    configure_sync_logging(log_path, interactive=False)
    try:
        assert len(logger.handlers) == 2
        assert sum(
            isinstance(handler, RotatingFileHandler)
            for handler in logger.handlers
        ) == 1
        assert sum(
            type(handler) is logging.StreamHandler
            for handler in logger.handlers
        ) == 1
    finally:
        for handler in tuple(logger.handlers):
            handler.close()
            logger.removeHandler(handler)
