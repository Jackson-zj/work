from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from openpyxl import Workbook

from arrival_notification.db import Repository
from arrival_notification.importer import read_initial_order_codes
from arrival_notification.inventory import (
    aggregate_demand, composable_quantity, composition_quantities, is_ready,
)
from arrival_notification.models import OrderDetail, OrderLine
from arrival_notification.sync import SyncError, sync_complete_days


TZ = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 8, 4, 12, tzinfo=TZ)


def test_excel_import_preserves_identifiers(tmp_path):
    path = tmp_path / "orders.xlsx"
    book = Workbook(); sheet = book.active
    sheet.append(["序号", "赛盒系统订单号"]); sheet.append([1, "000123"]); sheet.append([2, "000123"])
    book.save(path)
    assert read_initial_order_codes(path) == ["000123"]


def test_sync_queries_complete_range_once_and_applies_order_status(tmp_path):
    repo = Repository(tmp_path / "db.sqlite3"); repo.initialize()
    repo.upsert_pending_orders(["VOID", "DROP", "DONE", "HISTORY"], NOW)
    repo.complete_order("DONE", NOW)
    repo.commit_discovered_range([], [], ["HISTORY"], date(2026, 7, 30), NOW)
    calls = []

    class Source:
        def list_updated(self, start, end):
            calls.append((start, end))
            return [
                {"orderCode": "NORMAL", "orderStatus": 0,
                 "serviceAdminName": "运营甲",
                 "addTime": "2020-01-01 00:00:00", "updateTime": "2026-08-04 12:00:00"},
                {"orderCode": "DROP", "orderStatus": 0, "serviceAdminName": "乔艳丽",
                 "addTime": "", "updateTime": ""},
                {"orderCode": "MISSING", "orderStatus": 0,
                 "addTime": "", "updateTime": ""},
                {"orderCode": "VOID", "orderStatus": 2, "addTime": "", "updateTime": ""},
                {"orderCode": "DRAFT", "orderStatus": -1, "addTime": "", "updateTime": ""},
                {"orderCode": "REVIEW", "orderStatus": 1, "addTime": "", "updateTime": ""},
                {"orderCode": "LOCKED", "orderStatus": 3, "addTime": "", "updateTime": ""},
                {"orderCode": "SHIP-LOCKED", "orderStatus": 4, "addTime": "", "updateTime": ""},
                {"orderCode": "FINISHED", "orderStatus": 5, "addTime": "", "updateTime": ""},
            ]

    inserted = sync_complete_days(
        repo, Source(), date(2026, 8, 5), TZ, date(2026, 7, 30), {"运营甲"}
    )

    assert inserted == 1
    assert calls == [(
        datetime(2026, 7, 30, 0, 0, tzinfo=TZ),
        datetime(2026, 8, 4, 23, 59, 59, tzinfo=TZ),
    )]
    assert repo.pending_order_codes() == ["NORMAL"]
    rows = repo.connection.execute(
        "SELECT order_code,status,operator FROM orders ORDER BY order_code"
    ).fetchall()
    assert [tuple(row) for row in rows] == [
        ("DONE", "completed", None),
        ("HISTORY", "voided", None),
        ("NORMAL", "pending", "运营甲"),
        ("VOID", "voided", None),
    ]
    assert repo.get_or_create_next_sync_date(date.min) == date(2026, 8, 5)


@pytest.mark.parametrize("row", [
    {"orderCode": "A"},
    {"orderCode": "A", "orderStatus": "draft"},
    {"orderCode": "A", "orderStatus": -2},
    {"orderCode": "A", "orderStatus": 6},
])
def test_invalid_order_status_does_not_advance_range(tmp_path, row):
    repo = Repository(tmp_path / "db.sqlite3"); repo.initialize()

    class Source:
        def list_updated(self, start, end): return [row]

    with pytest.raises(SyncError, match=r"failed to sync 2026-07-30\.\.2026-08-04"):
        sync_complete_days(repo, Source(), date(2026, 8, 5), TZ, date(2026, 7, 30), {"运营甲"})
    assert repo.pending_order_codes() == []
    assert repo.get_or_create_next_sync_date(date.min) == date(2026, 7, 30)


def test_failed_day_does_not_advance(tmp_path):
    repo = Repository(tmp_path / "db.sqlite3"); repo.initialize()
    class Source:
        def list_updated(self, start, end): raise RuntimeError("offline")
    with pytest.raises(SyncError, match=r"failed to sync 2026-07-30\.\.2026-08-04"):
        sync_complete_days(repo, Source(), date(2026, 8, 5), TZ, date(2026, 7, 30), {"运营甲"})
    assert repo.get_or_create_next_sync_date(date.min) == date(2026, 7, 30)


def test_sync_does_not_call_source_when_cursor_has_reached_today(tmp_path):
    repo = Repository(tmp_path / "db.sqlite3"); repo.initialize()
    repo.set_next_sync_date(date(2026, 8, 5))

    class Source:
        def list_updated(self, start, end):
            pytest.fail("source must not be called without a complete date")

    assert sync_complete_days(
        repo, Source(), date(2026, 8, 5), TZ, date(2026, 7, 30), {"运营甲"}
    ) == 0


def test_repeated_demand_and_equality():
    order = OrderDetail("A", "", "op", NOW, NOW, (OrderLine("SKU", 2), OrderLine("SKU", 3)))
    assert aggregate_demand(order.lines) == {"SKU": 5}
    assert is_ready(order, {"SKU": 5}) is True
    assert is_ready(order, {"SKU": 4}) is False
    assert is_ready(order, {}) is False


def test_composition_quantities_uses_minimum_inventory_and_positive_demand():
    order = OrderDetail("A", "", "op", NOW, NOW, (
        OrderLine("A", 30), OrderLine("B", 50), OrderLine("C", 0),
    ))

    assert composition_quantities(order, {"A": 95, "B": 20, "C": 1000}) == (20, 30)


def test_composition_quantities_returns_available_and_required_sets():
    order = OrderDetail("A", "", "op", NOW, NOW, (
        OrderLine("A", 300), OrderLine("B", 500),
    ))

    assert composition_quantities(order, {"A": 150, "B": 250}) == (150, 300)


def test_composable_quantity_ignores_zero_and_combines_duplicate_skus():
    order = OrderDetail("A", "", "op", NOW, NOW, (
        OrderLine("A", 2), OrderLine("A", 4), OrderLine("B", 0), OrderLine("C", 9),
    ))

    assert composition_quantities(order, {"A": 10, "C": 7}) == (7, 6)


def test_composition_quantities_returns_zero_when_participating_sku_has_no_stock():
    order = OrderDetail("A", "", "op", NOW, NOW, (
        OrderLine("A", 30), OrderLine("B", 50), OrderLine("C", 0),
    ))

    assert composition_quantities(order, {"A": 95, "B": 0, "C": 1000}) == (0, 30)
    assert composition_quantities(order, {"A": 95, "C": 1000}) == (0, 30)


@pytest.mark.parametrize("inventory", [{}, {"A": 0}])
def test_composable_quantity_returns_zero_without_usable_inventory(inventory):
    order = OrderDetail("A", "", "op", NOW, NOW, (OrderLine("A", 2),))

    assert composable_quantity(order, inventory) == 0


def test_composable_quantity_returns_zero_without_positive_demand():
    order = OrderDetail("A", "", "op", NOW, NOW, (
        OrderLine("A", 0), OrderLine("B", -2),
    ))

    assert composable_quantity(order, {"A": 5, "B": 5}) == 0
    assert composition_quantities(order, {"A": 5, "B": 5}) == (0, 0)
