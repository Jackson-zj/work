from dataclasses import dataclass

from .models import BaseRecord, OrderDetail


@dataclass(frozen=True)
class ChangeSet:
    create: list[BaseRecord]
    update: list[BaseRecord]
    delete: list[BaseRecord]
    update_fields: dict[str, tuple[str, ...]]


_SAIHE_FIELDS = (
    ("order_code", "系统订单号"),
    ("description", "订单备注"),
    ("composable_quantity", "可组合数量"),
    ("required_quantity", "可组合数量"),
    ("operator", "运营"),
    ("add_time", "建单时间"),
    ("update_time", "修改时间"),
)


@dataclass(frozen=True)
class DedupResult:
    existing: dict[str, BaseRecord]
    duplicates: list[BaseRecord]
    duplicate_order_codes: int


def deduplicate_records(records: list[BaseRecord]) -> DedupResult:
    existing: dict[str, BaseRecord] = {}
    duplicates: list[BaseRecord] = []
    duplicate_codes: set[str] = set()
    score = lambda row: (row.status == "已处理", bool(row.user_note.strip()))
    for row in records:
        code = row.order_code.strip()
        if not code:
            continue
        current = existing.get(code)
        if current is None:
            existing[code] = row
            continue
        duplicate_codes.add(code)
        if score(row) > score(current):
            duplicates.append(current)
            existing[code] = row
        else:
            duplicates.append(row)
    return DedupResult(existing, duplicates, len(duplicate_codes))


def _convert(order: OrderDetail, current: BaseRecord | None = None) -> BaseRecord:
    return BaseRecord(current.record_id if current else "", order.order_code, order.description, order.operator,
        order.add_time, order.update_time, current.status if current else "待处理",
        current.handled_at if current else None, current.user_note if current else "",
        order.composable_quantity, order.required_quantity)


def plan_base_changes(ready_orders: dict[str, OrderDetail], existing: dict[str, BaseRecord],
                      duplicate_records=()) -> ChangeSet:
    create, update = [], []
    update_fields: dict[str, tuple[str, ...]] = {}
    for code, order in sorted(ready_orders.items()):
        current = existing.get(code)
        target = _convert(order, current)
        if current is None:
            create.append(target)
            continue
        changed = tuple(dict.fromkeys(
            label for attribute, label in _SAIHE_FIELDS
            if getattr(current, attribute) != getattr(target, attribute)
        ))
        if changed:
            update.append(target)
            update_fields[code] = changed
    delete = [row for code, row in sorted(existing.items()) if row.status == "待处理" and code not in ready_orders]
    seen = {row.record_id or id(row) for row in delete}
    for row in duplicate_records:
        key = row.record_id or id(row)
        if key not in seen:
            delete.append(row); seen.add(key)
    return ChangeSet(create, update, delete, update_fields)


def reconcile_completed(repo, records: dict[str, BaseRecord], now):
    return [code for code, row in records.items() if row.status == "已处理" and repo.complete_order(code, now)]
