from datetime import datetime

from arrival_notification.app import evaluate_pending_orders
from arrival_notification.models import OrderDetail, OrderLine


NOW = datetime(2026, 8, 4)


def test_evaluate_pending_orders_omits_zero_available_even_with_positive_required_quantity():
    class Saihe:
        def get_order(self, code):
            qty = 2 if code == "A" else 4
            return OrderDetail(code, "", "op", NOW, NOW, (OrderLine("SKU-"+code, qty),))
        def get_inventory(self, skus): return {"SKU-A": 2, "SKU-B": 0}
    ready = evaluate_pending_orders(["A", "B"], Saihe(), {"op"})
    assert list(ready) == ["A"]
    assert ready["A"].required_quantity == 2


def test_evaluate_pending_orders_returns_positive_composable_quantities():
    class Saihe:
        def get_order(self, code):
            lines = (
                (OrderLine("A", 30), OrderLine("B", 50))
                if code == "READY"
                else (OrderLine("C", 4),)
            )
            return OrderDetail(code, "", "op", NOW, NOW, lines)

        def get_inventory(self, skus):
            return {"A": 95, "B": 260, "C": 0}

    ready = evaluate_pending_orders(["READY", "EMPTY"], Saihe(), {"op"})

    assert list(ready) == ["READY"]
    assert ready["READY"].composable_quantity == 95
    assert ready["READY"].required_quantity == 30


def test_evaluate_pending_orders_filters_operators_before_inventory_lookup():
    class Saihe:
        def __init__(self):
            self.inventory_skus = None

        def get_order(self, code):
            operator = "运营" if code == "KEEP" else "乔艳丽"
            return OrderDetail(code, "", operator, NOW, NOW, (OrderLine(code, 1),))

        def get_inventory(self, skus):
            self.inventory_skus = skus
            return {"KEEP": 2, "SKIP": 2}

    saihe = Saihe()

    ready = evaluate_pending_orders(["KEEP", "SKIP"], saihe, {"运营"})

    assert list(ready) == ["KEEP"]
    assert saihe.inventory_skus == ["KEEP"]


def test_evaluate_pending_orders_skips_inventory_when_no_operator_is_allowed():
    class Saihe:
        def get_order(self, code):
            return OrderDetail(code, "", "乔艳丽", NOW, NOW, (OrderLine("SKU", 1),))

        def get_inventory(self, skus):
            raise AssertionError("inventory must not be called")

    assert evaluate_pending_orders(["SKIP"], Saihe(), {"运营"}) == {}
