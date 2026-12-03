from dataclasses import replace
from decimal import Decimal

import pytest
from openpyxl import Workbook

from app.kingsoft_reader import (
    DEPARTMENT1_SHEETS,
    KingsoftWorkbookReader,
    SalesPlanSource,
    SourceReadError,
    merge_source_plans,
)
from app.sync_sales_plan import validate_department1_sales_plan


@pytest.fixture
def workbook_path(tmp_path):
    book = Workbook()
    book.remove(book.active)
    for country in ("DE", "UK"):
        for category in ("派对", "其他"):
            sheet = book.create_sheet(f"{category}{country}")
            sheet.append([None] * 4 + ["预估单量-终版"] + [None] * 11)
            sheet.append(["自定义SKU", "ASIN", "运营", "产品中文名称", *range(1, 13)])
            asin = f"{category}-{country}"
            sheet.append([f"SKU-{asin}", asin, "运营甲", "产品", *range(1, 13)])
    # The old summary sheets must not be required or read.
    book.create_sheet("总DE")
    book.create_sheet("总UK")
    path = tmp_path / "europe.xlsx"
    book.save(path)
    book.close()
    return path


def test_four_sheets_validate_and_merge_into_two_country_datasets(workbook_path):
    validate_department1_sales_plan(workbook_path, 2026)
    reader = KingsoftWorkbookReader()
    for dataset_id, country, sheet_names in DEPARTMENT1_SHEETS:
        plans = []
        for name in sheet_names:
            sheet_plans, issues = reader.load_source(
                workbook_path,
                SalesPlanSource(dataset_id, country, name, "预估单量-终版", 2026),
            )
            assert issues == []
            plans.extend(sheet_plans)
        merged, issues = merge_source_plans(plans)
        assert issues == []
        assert [plan.key.asin for plan in merged] == [f"派对-{country}", f"其他-{country}"]
        assert all(plan.dataset_id == dataset_id and plan.country == country for plan in merged)
        assert all(plan.monthly_targets["2026-10"] == Decimal("10") for plan in merged)


@pytest.mark.parametrize("group_year", [2026, 2025])
def test_year_prefixed_group_only_accepts_current_year(workbook_path, group_year):
    from openpyxl import load_workbook

    book = load_workbook(workbook_path)
    book["其他UK"].cell(1, 5, f"{group_year}年预估单量-终版")
    book.save(workbook_path)
    book.close()
    if group_year == 2026:
        validate_department1_sales_plan(workbook_path, 2026)
        plans, issues = KingsoftWorkbookReader().load_source(
            workbook_path,
            SalesPlanSource("department1_uk", "UK", "其他UK", "预估单量-终版", 2026),
        )
        assert issues == []
        assert plans[0].monthly_targets["2026-10"] == Decimal("10")
    else:
        with pytest.raises(SourceReadError):
            validate_department1_sales_plan(workbook_path, 2026)


def test_plain_and_year_prefixed_groups_are_still_ambiguous(workbook_path):
    from openpyxl import load_workbook

    book = load_workbook(workbook_path)
    sheet = book["其他UK"]
    sheet.cell(1, 17, "2026年预估单量-终版")
    for month in range(1, 13):
        sheet.cell(2, 16 + month, month)
    book.save(workbook_path)
    book.close()
    with pytest.raises(SourceReadError, match="其他UK.*必须且只能"):
        validate_department1_sales_plan(workbook_path, 2026)


@pytest.mark.parametrize("missing", ["派对DE", "其他DE", "派对UK", "其他UK"])
def test_validator_rejects_missing_new_sheet_even_with_old_summaries(workbook_path, missing):
    from openpyxl import load_workbook

    book = load_workbook(workbook_path)
    del book[missing]
    book.save(workbook_path)
    book.close()
    with pytest.raises(SourceReadError, match=missing):
        validate_department1_sales_plan(workbook_path, 2026)


@pytest.mark.parametrize("conflict", [False, True])
def test_cross_sheet_duplicates_keep_existing_conflict_rules(workbook_path, conflict):
    plans, _ = KingsoftWorkbookReader().load_source(
        workbook_path,
        SalesPlanSource("department1_de", "DE", "派对DE", "预估单量-终版", 2026),
    )
    first = replace(plans[0], source_rows=(3, 4))
    second = replace(first, source_rows=(8,), operator="运营乙" if conflict else first.operator)
    merged, issues = merge_source_plans([first, second])
    if conflict:
        assert merged == []
        assert [issue.code for issue in issues] == ["PLAN_CONFLICT"]
        assert issues[0].source_rows == (3, 4, 8)
    else:
        assert issues == []
        assert len(merged) == 1
        assert merged[0].source_rows == (3, 4, 8)
        assert merged[0].monthly_targets == first.monthly_targets
