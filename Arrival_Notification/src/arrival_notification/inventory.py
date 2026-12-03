from collections import defaultdict
from collections.abc import Iterable, Mapping

from .models import OrderDetail, OrderLine


def aggregate_demand(lines: Iterable[OrderLine]) -> dict[str, int]:
    result: dict[str, int] = defaultdict(int)
    for line in lines:
        if line.sku and line.product_num > 0:
            result[line.sku] += line.product_num
    return dict(result)


def is_ready(order: OrderDetail, inventory: Mapping[str, int]) -> bool:
    demand = aggregate_demand(order.lines)
    return bool(demand) and all(sku in inventory and inventory[sku] >= quantity for sku, quantity in demand.items())


def composable_quantity(order: OrderDetail, inventory: Mapping[str, int]) -> int:
    return composition_quantities(order, inventory)[0]


def composition_quantities(
    order: OrderDetail, inventory: Mapping[str, int]
) -> tuple[int, int]:
    demand = aggregate_demand(order.lines)
    if not demand:
        return 0, 0
    available = min(max(0, int(inventory.get(sku, 0))) for sku in demand)
    required = min(demand.values())
    return available, required
