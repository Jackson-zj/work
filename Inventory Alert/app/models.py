from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from types import MappingProxyType
from typing import Any, Mapping


@dataclass(frozen=True, slots=True)
class ProductKey:
    asin: str
    client_sku: str


@dataclass(frozen=True, slots=True)
class SalesPlan:
    key: ProductKey
    operator: str
    product_name: str
    monthly_targets: Mapping[str, Decimal]
    source_rows: tuple[int, ...]
    dataset_id: str = "department2_us"
    country: str = "US"
    aggregate_member_asins: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "monthly_targets", MappingProxyType(dict(self.monthly_targets))
        )


@dataclass(frozen=True, slots=True)
class ListingStock:
    key: ProductKey
    listing_id: int
    order_source_id: int
    order_source_name: str
    available_inventory: Decimal
    delivering: Decimal
    purchasing: Decimal


@dataclass(frozen=True, slots=True)
class InventoryEvaluation:
    plan: SalesPlan
    listing: ListingStock
    current_month: str
    next_month: str
    current_target: Decimal
    next_target: Decimal
    required_stock: Decimal
    support_stock: Decimal
    shortage: Decimal
    current_month_sales: Decimal = Decimal("0")
    overseas_inventory: Decimal = Decimal("0")
    in_transit_stock: Decimal = Decimal("0")
    estimated_stockout_date: date | None = None
    system_notice: str = ""
    following_month: str = ""
    following_target: Decimal = Decimal("0")
    inventory_client_skus: tuple[str, ...] = ()

    @property
    def is_shortage(self) -> bool:
        return self.shortage > 0


@dataclass(frozen=True, slots=True)
class DataIssue:
    code: str
    message: str
    key: ProductKey | None = None
    source_rows: tuple[int, ...] = ()
    details: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "details", MappingProxyType(dict(self.details)))

