from decimal import Decimal

import pytest
from openpyxl import Workbook

from app.kingsoft_reader import KingsoftWorkbookReader, SalesPlanSource, SourceReadError


def workbook(tmp_path, labels, extra_labels=()):
    book = Workbook()
    sheet = book.active
    sheet.title = "总表"
    sheet.append([None] * 4 + ["目标"])
    sheet.append(["自定义SKU", "ASIN", "运营", "产品中文名称", *labels, *extra_labels])
    sheet.append(["SKU", "ASIN", "运营甲", "产品", *range(1, len(labels) + 1), *([9999] * len(extra_labels))])
    path = tmp_path / "plan.xlsx"
    book.save(path)
    book.close()
    return path


@pytest.mark.parametrize("numeric", [False, True])
def test_reads_continuous_cross_year_targets_and_ignores_restarted_amounts(tmp_path, numeric):
    labels = [*range(1, 13), *range(1, 7)] if numeric else [
        *[f"2026.{m}" for m in range(1, 13)], *[f"2027.{m}" for m in range(1, 7)],
    ]
    extra = () if numeric else [f"2026.{m}" for m in range(1, 13)]
    path = workbook(tmp_path, labels, extra)
    plans, issues = KingsoftWorkbookReader().load_source(
        path, SalesPlanSource("department2_us", "US", "总表", "目标", 2026),
    )
    assert issues == []
    assert plans[0].monthly_targets["2027-01"] == Decimal("13")
    assert plans[0].monthly_targets["2027-06"] == Decimal("18")
    assert plans[0].monthly_targets["2026-01"] == Decimal("1")
    assert len(plans[0].monthly_targets) == 18


def test_missing_required_cross_year_month_fails_before_reading_products(tmp_path):
    path = workbook(tmp_path, range(1, 13))
    source = SalesPlanSource("department2_us", "US", "总表", "目标", 2026,
                            required_months=("2026-11", "2026-12", "2027-01"))
    with pytest.raises(SourceReadError, match="2027-01"):
        KingsoftWorkbookReader().load_source(path, source)


def test_rejects_skipped_month_in_extended_columns(tmp_path):
    path = workbook(tmp_path, [*range(1, 13), 1, 3])
    with pytest.raises(SourceReadError):
        KingsoftWorkbookReader().load_source(
            path, SalesPlanSource("department2_us", "US", "总表", "目标", 2026),
        )


def test_anchor_year_is_independent_of_required_window(tmp_path):
    path = workbook(tmp_path, [*range(1, 13), *range(1, 7)])
    source = SalesPlanSource("department1_de", "DE", "总表", "目标", 2026,
                            required_months=("2027-01", "2027-02", "2027-03"))
    plans, _ = KingsoftWorkbookReader().load_source(path, source)
    assert plans[0].monthly_targets["2027-01"] == Decimal("13")


@pytest.mark.parametrize("month", [11, 12, 1])
def test_sync_validator_uses_run_window_and_configured_anchor(tmp_path, month):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from app.config import Settings
    from app.sync_sales_plan import build_sync_targets

    path = workbook(tmp_path, [*range(1, 13), *range(1, 7)])
    settings = Settings("url", 1, "id", "secret", "hook", sales_plan_file_path=path)
    year = 2027 if month == 1 else 2026
    target = build_sync_targets(settings, datetime(year, month, 1, tzinfo=ZoneInfo("Asia/Shanghai")))[0]
    target.validator(path)


def test_sync_rejects_missing_january_before_publishing(tmp_path):
    from datetime import datetime, UTC
    from app.config import Settings
    from app.sync_sales_plan import build_sync_targets
    from app.sales_plan_sync import sync_sales_plan, SalesPlanSyncError

    path = workbook(tmp_path, range(1, 13))
    payload = path.read_bytes()
    destination = tmp_path / "published.xlsx"
    destination.write_bytes(b"existing")
    receipt = tmp_path / "receipt.json"
    now = datetime(2026, 11, 2, tzinfo=UTC)
    settings = Settings("url", 1, "id", "secret", "hook")
    class Downloader:
        def download(self, target):
            target.write_bytes(payload)
    with pytest.raises(SalesPlanSyncError):
        sync_sales_plan(Downloader(), destination, receipt, now, "https://example.test/source",
                        validator=build_sync_targets(settings, now)[0].validator)
    assert destination.read_bytes() == b"existing"
    assert not receipt.exists()


def test_blank_cross_year_cell_remains_zero(tmp_path):
    from openpyxl import load_workbook
    path = workbook(tmp_path, [*range(1, 13), 1, 2, 3])
    book = load_workbook(path)
    book.active.cell(3, 17).value = None
    book.save(path)
    book.close()
    plans, issues = KingsoftWorkbookReader().load_source(
        path, SalesPlanSource("department2_us", "US", "总表", "目标", 2026),
    )
    assert issues == []
    assert plans[0].monthly_targets["2027-01"] == 0
