from __future__ import annotations

from datetime import UTC, datetime
from contextlib import contextmanager

import pytest
from openpyxl import Workbook


NOW = datetime(2026, 7, 24, 0, 40, tzinfo=UTC)


def save_valid_plan(path):
    book = Workbook()
    sheet = book.active
    sheet.title = "总表"
    sheet.append([None, None, None, None, "目标", *([None] * 11)])
    sheet.append([
        "自定义SKU", "ASIN", "运营", "产品中文名称",
        *[f"2026.{month}" for month in range(1, 13)],
    ])
    sheet.append([
        "SKU-1", "B0192VWSSY", "沈涛", "产品",
        *range(101, 113),
    ])
    book.save(path)


class Downloader:
    def __init__(self, writer):
        self.writer = writer
        self.destinations = []

    def download(self, destination):
        self.destinations.append(destination)
        self.writer(destination)


class RecordingProgress:
    def __init__(self):
        self.events = []

    @contextmanager
    def stage(self, name):
        self.events.append(("start", name))
        try:
            yield
        except BaseException:
            self.events.append(("failure", name))
            raise
        else:
            self.events.append(("complete", name))


def test_sync_publishes_exact_configured_name_and_receipt(tmp_path):
    from app.sales_plan_freshness import require_fresh_sales_plan
    from app.sales_plan_sync import sync_sales_plan

    destination = tmp_path / "运营二部目标.xlsx"
    destination.write_bytes(b"old")
    unrelated = tmp_path / "运营二部目标 (1).xlsx"
    unrelated.write_bytes(b"unrelated")
    receipt = tmp_path / "sync.json"
    downloader = Downloader(save_valid_plan)

    result = sync_sales_plan(
        downloader,
        destination,
        receipt,
        NOW,
        "https://www.kdocs.cn/l/cvf2ATpWxKTx",
    )

    assert result.published_path == destination
    assert destination.read_bytes()[:2] == b"PK"
    assert unrelated.read_bytes() == b"unrelated"
    assert (tmp_path / "运营二部目标.previous.xlsx").read_bytes() == b"old"
    assert downloader.destinations[0] != destination
    require_fresh_sales_plan(receipt, destination, NOW, "Asia/Shanghai")


def test_sync_reports_validation_publish_and_receipt_stages(tmp_path):
    from app.sales_plan_sync import sync_sales_plan

    destination = tmp_path / "plan.xlsx"
    destination.write_bytes(b"old")
    progress = RecordingProgress()

    sync_sales_plan(
        Downloader(save_valid_plan),
        destination,
        tmp_path / "sync.json",
        NOW,
        "https://www.kdocs.cn/l/source",
        progress=progress,
    )

    assert progress.events == [
        ("start", "校验 Excel 内容"),
        ("complete", "校验 Excel 内容"),
        ("start", "备份现有销售计划"),
        ("complete", "备份现有销售计划"),
        ("start", "原子发布新文件"),
        ("complete", "原子发布新文件"),
        ("start", "计算摘要并写入同步回执"),
        ("complete", "计算摘要并写入同步回执"),
    ]


def test_sync_reports_failed_validation_stage(tmp_path):
    from app.sales_plan_sync import SalesPlanSyncError, sync_sales_plan

    progress = RecordingProgress()
    with pytest.raises(SalesPlanSyncError, match="invalid"):
        sync_sales_plan(
            Downloader(lambda path: path.write_bytes(b"not-an-xlsx")),
            tmp_path / "plan.xlsx",
            tmp_path / "sync.json",
            NOW,
            "https://www.kdocs.cn/l/source",
            progress=progress,
        )

    assert progress.events[-2:] == [
        ("start", "校验 Excel 内容"),
        ("failure", "校验 Excel 内容"),
    ]


@pytest.mark.parametrize("writer", [
    lambda path: path.write_bytes(b"not-an-xlsx"),
    lambda path: Workbook().save(path),
])
def test_invalid_download_keeps_formal_plan_and_has_no_receipt(tmp_path, writer):
    from app.sales_plan_sync import SalesPlanSyncError, sync_sales_plan

    destination = tmp_path / "plan.xlsx"
    destination.write_bytes(b"old-plan")
    receipt = tmp_path / "sync.json"

    with pytest.raises(SalesPlanSyncError):
        sync_sales_plan(
            Downloader(writer),
            destination,
            receipt,
            NOW,
            "https://www.kdocs.cn/l/source",
        )

    assert destination.read_bytes() == b"old-plan"
    assert not receipt.exists()
    assert list(tmp_path.glob("*.download-*.xlsx")) == []


def test_download_exception_keeps_formal_plan(tmp_path):
    from app.sales_plan_sync import SalesPlanSyncError, sync_sales_plan

    destination = tmp_path / "plan.xlsx"
    destination.write_bytes(b"old-plan")

    def fail(_path):
        raise RuntimeError("browser unavailable")

    with pytest.raises(SalesPlanSyncError, match="download failed"):
        sync_sales_plan(
            Downloader(fail),
            destination,
            tmp_path / "sync.json",
            NOW,
            "https://www.kdocs.cn/l/source",
        )

    assert destination.read_bytes() == b"old-plan"


def test_sync_uses_supplied_workbook_validator(tmp_path):
    from app.sales_plan_sync import sync_sales_plan

    destination = tmp_path / "department1.xlsx"
    validated = []

    sync_sales_plan(
        Downloader(lambda path: path.write_bytes(b"department1-plan")),
        destination,
        tmp_path / "department1-sync.json",
        NOW,
        "https://www.kdocs.cn/l/department1",
        validator=lambda path: validated.append(path.read_bytes()),
    )

    assert validated == [b"department1-plan"]
    assert destination.read_bytes() == b"department1-plan"


def test_supplied_validator_failure_keeps_formal_plan(tmp_path):
    from app.sales_plan_sync import SalesPlanSyncError, sync_sales_plan

    destination = tmp_path / "department1.xlsx"
    destination.write_bytes(b"old-plan")
    receipt = tmp_path / "department1-sync.json"

    def reject(_path):
        raise ValueError("missing department1 sheets")

    with pytest.raises(SalesPlanSyncError, match="invalid"):
        sync_sales_plan(
            Downloader(lambda path: path.write_bytes(b"new-plan")),
            destination,
            receipt,
            NOW,
            "https://www.kdocs.cn/l/department1",
            validator=reject,
        )

    assert destination.read_bytes() == b"old-plan"
    assert not receipt.exists()
