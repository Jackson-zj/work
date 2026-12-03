from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class OrderLine:
    sku: str
    product_num: int


@dataclass(frozen=True)
class OrderDetail:
    order_code: str
    description: str
    operator: str
    add_time: datetime
    update_time: datetime
    lines: tuple[OrderLine, ...]
    composable_quantity: int = 0
    required_quantity: int = 0


@dataclass(frozen=True)
class BaseRecord:
    record_id: str
    order_code: str
    description: str
    operator: str
    add_time: datetime
    update_time: datetime
    status: str = "待处理"
    handled_at: datetime | None = None
    user_note: str = ""
    composable_quantity: int = 0
    required_quantity: int = 0


@dataclass(frozen=True)
class FeishuResource:
    app_token: str
    table_id: str
    base_url: str


@dataclass(frozen=True)
class NotificationStats:
    total_reminders: int = 0
    operators_due: int = 0
    attempted: int = 0
    succeeded: int = 0
    failed: int = 0
    mode: str = "disabled"
