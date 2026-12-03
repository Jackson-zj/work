from __future__ import annotations

from dataclasses import replace

from .inventory import aggregate_demand, composition_quantities


def evaluate_pending_orders(order_codes, saihe, allowed_operators):
    orders = {code: saihe.get_order(code) for code in order_codes}
    orders = {
        code: order for code, order in orders.items()
        if order.operator in allowed_operators
    }
    skus = sorted({sku for order in orders.values() for sku in aggregate_demand(order.lines)})
    if not skus:
        return {}
    inventory = saihe.get_inventory(skus)
    evaluated = {}
    for code, order in orders.items():
        available, required = composition_quantities(order, inventory)
        evaluated[code] = replace(
            order, composable_quantity=available, required_quantity=required
        )
    return {
        code: order for code, order in evaluated.items()
        if order.composable_quantity > 0
    }
