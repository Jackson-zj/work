from pathlib import Path
from decimal import Decimal

from openpyxl import Workbook

from app.models import ProductKey


CORE_HEADERS = ["自定义SKU", "ASIN", "运营", "产品中文名称"]
MONTH_HEADERS = [2026.1, 2026.2, 2026.3, 2026.4, 2026.5, 2026.6,
                 2026.7, 2026.8, 2026.9, 2026.10, 2026.11, 2026.12]
HEADERS = [*CORE_HEADERS, *MONTH_HEADERS]


def target_row(sku, asin, operator, product_name, targets):
    return [sku, asin, operator, product_name, *([None] * 7), *targets]


def make_workbook(tmp_path: Path, rows: list[list[object]]) -> Path:
    book = Workbook()
    sheet = book.active
    sheet.title = "总表"
    sheet.append(["说明"])
    sheet.append([None] * len(CORE_HEADERS) + ["目标"])
    sheet.append(HEADERS)
    for row in rows:
        sheet.append(row)
    path = tmp_path / "plan.xlsx"
    book.save(path)
    return path


def test_duplicate_equal_rows_collapse(tmp_path):
    from app.kingsoft_reader import KingsoftWorkbookReader

    path = make_workbook(tmp_path, [
        target_row("WD0000008", "B0192VWSSY", "沈涛", "48片叠叠高", [20986, 13491, 11242.5, 13491, 13491]),
        target_row(" WD0000008 ", "b0192vwssy", "沈涛", "48片叠叠高", ["20986", 13491, 11242.5, 13491, 13491]),
    ])
    plans, issues = KingsoftWorkbookReader().load_sales_plan(path)
    assert len(plans) == 1
    assert plans[0].key == ProductKey("B0192VWSSY", "WD0000008")
    assert plans[0].source_rows == (4, 5)
    assert issues == []


def test_duplicate_conflicting_rows_are_issue(tmp_path):
    from app.kingsoft_reader import KingsoftWorkbookReader

    path = make_workbook(tmp_path, [
        target_row("WD0000008", "B0192VWSSY", "沈涛", "48片叠叠高", [20986, 13491, 11242.5, 13491, 13491]),
        target_row("WD0000008", "B0192VWSSY", "沈涛", "48片叠叠高", [21000, 13491, 11242.5, 13491, 13491]),
    ])
    plans, issues = KingsoftWorkbookReader().load_sales_plan(path)
    assert plans == []
    assert issues[0].code == "PLAN_CONFLICT"


def test_blank_month_is_zero_without_issue(tmp_path):
    from app.kingsoft_reader import KingsoftWorkbookReader

    path = make_workbook(tmp_path, [
        target_row("WD0000008", "B0192VWSSY", "沈涛", "48片叠叠高", [None, 90, 100, 110, 120]),
    ])
    plans, issues = KingsoftWorkbookReader().load_sales_plan(path)

    assert len(plans) == 1
    assert plans[0].monthly_targets["2026-08"] == Decimal("0")
    assert plans[0].monthly_targets["2026-09"] == Decimal("90")
    assert issues == []


def test_nonblank_invalid_month_remains_issue(tmp_path):
    from app.kingsoft_reader import KingsoftWorkbookReader

    path = make_workbook(tmp_path, [
        target_row("WD0000008", "B0192VWSSY", "沈涛", "48片叠叠高", ["invalid", 90, 100, 110, 120]),
    ])
    plans, issues = KingsoftWorkbookReader().load_sales_plan(path)

    assert plans == []
    assert issues[0].code == "INVALID_TARGET"


def test_populated_row_with_blank_asin_is_silently_skipped(tmp_path):
    from app.kingsoft_reader import KingsoftWorkbookReader

    path = make_workbook(tmp_path, [
        target_row(None, None, "沈涛", "48片叠叠高", [20986, 13491, 11242.5, 13491, 13491]),
    ])
    plans, issues = KingsoftWorkbookReader().load_sales_plan(path)
    assert plans == []
    assert issues == []


def test_blank_client_sku_does_not_block_valid_asin(tmp_path):
    from app.kingsoft_reader import KingsoftWorkbookReader

    path = make_workbook(tmp_path, [
        target_row(None, "B0192VWSSY", "沈湛", "48片叠叠高", [20986, 13491, 11242.5, 13491, 13491]),
    ])

    plans, issues = KingsoftWorkbookReader().load_sales_plan(path)

    assert len(plans) == 1
    assert plans[0].key == ProductKey("B0192VWSSY", "")
    assert issues == []


def test_same_asin_with_different_plan_skus_is_reported_as_conflict(tmp_path):
    from app.kingsoft_reader import KingsoftWorkbookReader

    path = make_workbook(tmp_path, [
        target_row("PLAN-A", "B0192VWSSY", "沈湛", "48片叠叠高", [20986, 13491, 11242.5, 13491, 13491]),
        target_row("PLAN-B", "B0192VWSSY", "沈湛", "48片叠叠高", [20986, 13491, 11242.5, 13491, 13491]),
    ])

    plans, issues = KingsoftWorkbookReader().load_sales_plan(path)

    assert plans == []
    assert issues[0].code == "PLAN_CONFLICT"


def test_reader_uses_named_total_sheet_instead_of_active_sheet(tmp_path):
    from app.kingsoft_reader import KingsoftWorkbookReader

    book = Workbook()
    active = book.active
    active.title = "说明"
    active.append(["这不是计划表"])
    total = book.create_sheet("总表")
    total.append([None] * len(CORE_HEADERS) + ["目标"])
    total.append(HEADERS)
    total.append(target_row(
        "WD0000008", "B0192VWSSY", "沈涛", "48片叠叠高",
        [20986, 13491, 11242.5, 13491, 13491],
    ))
    path = tmp_path / "plan.xlsx"
    book.save(path)

    plans, issues = KingsoftWorkbookReader().load_sales_plan(path)

    assert len(plans) == 1
    assert issues == []


def test_reader_reports_missing_total_sheet(tmp_path):
    from app.kingsoft_reader import KingsoftWorkbookReader, SourceReadError
    import pytest

    book = Workbook()
    book.active.title = "Sheet1"
    path = tmp_path / "plan.xlsx"
    book.save(path)

    with pytest.raises(SourceReadError, match="总表"):
        KingsoftWorkbookReader().load_sales_plan(path)


def test_department2_reader_uses_target_group_not_operational_target(tmp_path):
    from app.kingsoft_reader import KingsoftWorkbookReader

    book = Workbook()
    sheet = book.active
    sheet.title = "总表"
    group_row = [None] * len(CORE_HEADERS)
    for title in ("目标", "运营目标", "运营目标销售额"):
        group_row.extend([title, *([None] * 11)])
    sheet.append(group_row)
    sheet.append([*CORE_HEADERS, *MONTH_HEADERS, *MONTH_HEADERS, *MONTH_HEADERS])
    sheet.append([
        "WD0000008", "B0192VWSSY", "沈涛", "48片叠叠高",
        *range(101, 113),
        *range(201, 213),
        *range(301, 313),
    ])
    path = tmp_path / "plan.xlsx"
    book.save(path)

    plans, issues = KingsoftWorkbookReader().load_sales_plan(path)

    assert issues == []
    assert dict(plans[0].monthly_targets) == {
        "2026-07": Decimal("107"),
        "2026-08": Decimal("108"),
        "2026-09": Decimal("109"),
        "2026-10": Decimal("110"),
        "2026-11": Decimal("111"),
        "2026-12": Decimal("112"),
    }


def test_reader_reports_missing_target_group(tmp_path):
    import pytest
    from app.kingsoft_reader import KingsoftWorkbookReader, SourceReadError

    book = Workbook()
    sheet = book.active
    sheet.title = "总表"
    sheet.append([None] * len(CORE_HEADERS) + ["运营目标"])
    sheet.append(HEADERS)
    path = tmp_path / "plan.xlsx"
    book.save(path)

    with pytest.raises(SourceReadError, match="目标"):
        KingsoftWorkbookReader().load_sales_plan(path)


def test_reader_releases_workbook_file_after_reading(tmp_path):
    from app.kingsoft_reader import KingsoftWorkbookReader

    path = make_workbook(tmp_path, [
        target_row(
            "WD0000008", "B0192VWSSY", "沈涛", "48片叠叠高",
            [20986, 13491, 11242.5, 13491, 13491],
        ),
    ])

    KingsoftWorkbookReader().load_sales_plan(path)

    path.replace(tmp_path / "published.xlsx")


def test_department1_reader_uses_final_estimate_months(tmp_path):
    from app.kingsoft_reader import KingsoftWorkbookReader, SalesPlanSource

    book = Workbook()
    sheet = book.active
    sheet.title = "总DE"
    sheet.append([
        None, None, None, None,
        "历史销量", *([None] * 11),
        "预估单量-终版", *([None] * 11),
    ])
    sheet.append([
        "自定义SKU", "ASIN", "运营", "产品中文名称",
        *range(1, 13), *range(1, 13),
    ])
    sheet.append([
        "SKU-DE", "b0de123", "张三", "德国商品",
        *range(101, 113), *range(201, 213),
    ])
    path = tmp_path / "europe.xlsx"
    book.save(path)

    plans, issues = KingsoftWorkbookReader().load_source(
        path,
        SalesPlanSource(
            dataset_id="department1_de",
            country="DE",
            sheet_name="总DE",
            target_group="预估单量-终版",
            year=2026,
        ),
    )

    assert issues == []
    assert plans[0].dataset_id == "department1_de"
    assert plans[0].country == "DE"
    assert plans[0].key == ProductKey("B0DE123", "SKU-DE")
    assert dict(plans[0].monthly_targets) == {
        f"2026-{month:02d}": Decimal(str(200 + month))
        for month in range(1, 13)
    }
