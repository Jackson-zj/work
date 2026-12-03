from decimal import Decimal

import pytest
from openpyxl import Workbook

from app.models import ProductKey, SalesPlan


def plan(sku, asin, targets, *, dataset="department2_us", operator=None):
    return SalesPlan(
        ProductKey(asin, sku),
        operator or f"operator-{sku}",
        f"product-{sku}",
        {month: Decimal(str(value)) for month, value in targets.items()},
        (1,),
        dataset,
        "US",
    )


def test_load_sku_mapping_normalizes_cells_and_rejects_conflicts(tmp_path):
    from app.sku_aggregation import load_sku_mapping

    book = Workbook()
    sheet = book.active
    sheet.append(["产品编号", "产品编号-改（cos统一于一个编号）"])
    sheet.append([" A1 ", " A2 "])
    sheet.append(["A1", "A3"])
    path = tmp_path / "mapping.xlsx"
    book.save(path)

    mapping = load_sku_mapping(path)
    assert mapping["A1"] == "A2"
    assert mapping.conflicts == {"A1": ("A2", "A3")}


def test_group_mapped_plans_sums_missing_month_as_zero_and_uses_target_metadata():
    from app.sku_aggregation import group_mapped_plans

    plans = [
        plan("A1", "ASIN-1", {"2026-08": 10}),
        plan("A2", "ASIN-2", {"2026-08": 0, "2026-09": 7}),
        plan("A3", "ASIN-3", {}),
    ]

    grouped, issues = group_mapped_plans(
        plans, {"A1": "A2", "A2": "A2", "A3": "A2"}
    )

    assert issues == []
    assert len(grouped) == 1
    aggregate = grouped[0]
    assert aggregate.key == ProductKey("ASIN-2", "A2")
    assert aggregate.operator == "operator-A2"
    assert aggregate.product_name == "product-A2"
    assert dict(aggregate.monthly_targets) == {
        "2026-08": Decimal("10"),
        "2026-09": Decimal("7"),
    }
    assert aggregate.aggregate_member_asins == (
        "ASIN-1", "ASIN-2", "ASIN-3"
    )


def test_group_mapped_plans_reports_missing_target_and_keeps_unmapped_plan():
    from app.sku_aggregation import group_mapped_plans

    mapped = plan("A1", "ASIN-1", {"2026-08": 10})
    unmapped = plan("B1", "ASIN-B", {"2026-08": 4})

    grouped, issues = group_mapped_plans(
        [mapped, unmapped], {"A1": "A2", "A2": "A2"}
    )

    assert grouped == [unmapped]
    assert len(issues) == 1
    assert issues[0].code == "SKU_MAPPING_TARGET_MISSING"
    assert issues[0].key == mapped.key


def test_group_mapped_plans_never_combines_datasets():
    from app.sku_aggregation import group_mapped_plans

    us = plan("A1", "US-1", {"2026-08": 10})
    de = plan(
        "A2", "DE-2", {"2026-08": 5},
        dataset="department1_de",
    )

    grouped, issues = group_mapped_plans(
        [us, de], {"A1": "A2", "A2": "A2"}
    )

    assert len(grouped) == 1
    assert grouped[0].key == ProductKey("DE-2", "A2")
    assert grouped[0].aggregate_member_asins == ("DE-2",)
    assert [issue.code for issue in issues] == [
        "SKU_MAPPING_TARGET_MISSING",
    ]


def test_target_plan_joins_group_without_redundant_self_mapping():
    from app.sku_aggregation import group_mapped_plans

    grouped, issues = group_mapped_plans(
        [
            plan("A1", "ASIN-1", {"2026-08": 10}),
            plan("A2", "ASIN-2", {"2026-08": 0}),
        ],
        {"A1": "A2"},
    )

    assert issues == []
    assert len(grouped) == 1
    assert grouped[0].key == ProductKey("ASIN-2", "A2")
    assert grouped[0].aggregate_member_asins == ("ASIN-1", "ASIN-2")


def test_conflicting_target_metadata_skips_group():
    from app.sku_aggregation import group_mapped_plans

    grouped, issues = group_mapped_plans(
        [
            plan("A1", "ASIN-1", {"2026-08": 10}),
            plan("A2", "ASIN-2", {"2026-08": 0}),
            plan("A2", "ASIN-OTHER", {"2026-08": 0}),
        ],
        {"A1": "A2"},
    )

    assert grouped == []
    assert issues[0].code == "SKU_MAPPING_TARGET_CONFLICT"
