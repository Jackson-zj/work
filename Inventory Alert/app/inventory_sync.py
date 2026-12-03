from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from types import NotImplementedType
from typing import TypeAlias
from zoneinfo import ZoneInfo

from app.models import InventoryEvaluation


SheetCell: TypeAlias = str | int | None | list[str] | list[dict[str, str]]
FrozenValue: TypeAlias = str | int | None | Mapping[str, "FrozenValue"] | Sequence["FrozenValue"]
FrozenFields: TypeAlias = Mapping[str, FrozenValue]
Jsonable: TypeAlias = str | int | float | bool | None | dict[str, "Jsonable"] | list["Jsonable"]
PROCESS_FIELDS = frozenset({
    "处理状态",
    "开始预警时间",
    "处理完成时间",
    "备注",
})


class DuplicateAsinError(ValueError):
    """Raised when one side of a sync contains the same non-empty ASIN twice."""


class BlankDesiredAsinError(ValueError):
    """Raised when an inventory evaluation has no usable ASIN."""


class InvalidRemoteOperatorError(ValueError):
    """Raised when duplicate-ASIN records cannot be matched by operator."""


class _FrozenSequence(tuple):
    """Immutable sequence with intuitive equality against ordinary sequences."""

    __slots__ = ()

    def __new__(cls, items: Sequence[FrozenValue]) -> _FrozenSequence:
        return super().__new__(cls, items)

    def __eq__(self, other: object) -> bool | NotImplementedType:
        if isinstance(other, Sequence) and not isinstance(other, (str, bytes, bytearray)):
            return tuple(self) == tuple(other)
        return NotImplemented

    def __ne__(self, other: object) -> bool | NotImplementedType:
        result = self.__eq__(other)
        return NotImplemented if result is NotImplemented else not result

    def __repr__(self) -> str:
        return repr(list(self))


class _FrozenMapping(tuple, Mapping[str, FrozenValue]):
    """Slotless immutable mapping backed only by recursively frozen pairs."""

    __slots__ = ()

    def __new__(
        cls,
        pairs: Iterable[tuple[str, FrozenValue]],
    ) -> _FrozenMapping:
        return super().__new__(cls, pairs)

    def __getitem__(self, key: str) -> FrozenValue:
        for stored_key, value in tuple.__iter__(self):
            if stored_key == key:
                return value
        raise KeyError(key)

    def __iter__(self) -> Iterator[str]:
        return (key for key, _ in tuple.__iter__(self))

    def __contains__(self, key: object) -> bool:
        return any(stored_key == key for stored_key, _ in tuple.__iter__(self))

    def __len__(self) -> int:
        return tuple.__len__(self)

    def __eq__(self, other: object) -> bool | NotImplementedType:
        if not isinstance(other, Mapping):
            return NotImplemented
        if len(self) != len(other):
            return False
        return all(key in other and value == other[key] for key, value in tuple.__iter__(self))

    def __ne__(self, other: object) -> bool | NotImplementedType:
        result = self.__eq__(other)
        return NotImplemented if result is NotImplemented else not result

    def __repr__(self) -> str:
        return "{" + ", ".join(
            f"{key!r}: {value!r}" for key, value in tuple.__iter__(self)
        ) + "}"


def _freeze(value: object) -> FrozenValue:
    if isinstance(value, Mapping):
        return _FrozenMapping((key, _freeze(item)) for key, item in value.items())
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return _FrozenSequence(tuple(_freeze(item) for item in value))
    if isinstance(value, (str, int)) or value is None:
        return value
    raise TypeError(f"unsupported inventory sync payload value: {type(value).__name__}")


def to_jsonable(value: FrozenValue) -> Jsonable:
    """Return a fresh ordinary JSON-compatible payload for the Base API boundary."""
    if isinstance(value, Mapping):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [to_jsonable(item) for item in value]
    return value


@dataclass(frozen=True, slots=True)
class RemoteAlertRecord:
    record_id: str
    fields: Mapping[str, SheetCell]


@dataclass(frozen=True, slots=True)
class InventorySyncPlan:
    creates: tuple[FrozenFields, ...]
    updates: tuple[tuple[str, FrozenFields], ...]
    delete_record_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "creates",
            tuple(_freeze(fields) for fields in self.creates),
        )
        object.__setattr__(
            self,
            "updates",
            tuple((record_id, _freeze(fields)) for record_id, fields in self.updates),
        )
        object.__setattr__(self, "delete_record_ids", tuple(self.delete_record_ids))


def _asin(value: object) -> str:
    return str(value or "").strip().upper()


def _integer(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _beijing_midnight_ms(value: date | None) -> int | None:
    if value is None:
        return None
    midnight = datetime(
        value.year,
        value.month,
        value.day,
        tzinfo=ZoneInfo("Asia/Shanghai"),
    )
    return int(midnight.timestamp() * 1000)


def _is_blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _person_ids(value: object) -> tuple[str, ...] | None:
    if value is None:
        return ()
    if not isinstance(value, Sequence) or isinstance(
        value, (str, bytes, bytearray)
    ):
        return None
    result: list[str] = []
    for item in value:
        if isinstance(item, str):
            person_id = item.strip()
        elif isinstance(item, Mapping):
            raw_id = item.get("id")
            person_id = raw_id.strip() if isinstance(raw_id, str) else ""
        else:
            return None
        if not person_id:
            return None
        result.append(person_id)
    return tuple(result)


def _same_business_value(
    name: str, remote: object, desired: object
) -> bool:
    if name != "运营":
        return remote == desired
    remote_ids = _person_ids(remote)
    desired_ids = _person_ids(desired)
    return (
        remote_ids is not None
        and desired_ids is not None
        and remote_ids == desired_ids
    )


def unassigned_operator_name(fields: Mapping[str, object]) -> str | None:
    """Recognize only explicitly marked records with an empty person field."""
    if _person_ids(fields.get("运营")) != ():
        return None
    notice = fields.get("系统提示")
    if isinstance(notice, Sequence) and not isinstance(notice, str):
        notice = "".join(
            str(item.get("text", "")) if isinstance(item, Mapping) else str(item)
            for item in notice
        )
    if not isinstance(notice, str):
        return None
    for line in notice.splitlines():
        if line.startswith("原运营：") and line.endswith("；负责人待分配"):
            name = line[len("原运营："):-len("；负责人待分配")].strip()
            if name:
                return name
    return None


def _operator_key(fields: Mapping[str, object]) -> str:
    ids = _person_ids(fields.get("运营"))
    if ids and len(ids) == 1:
        return ids[0]
    name = unassigned_operator_name(fields)
    return f"unassigned:{name}" if name else ""


def _remote_operator_name(fields: Mapping[str, object]) -> str | None:
    unassigned = unassigned_operator_name(fields)
    if unassigned:
        return unassigned
    people = fields.get("运营")
    if (isinstance(people, Sequence) and not isinstance(people, str)
            and len(people) == 1 and isinstance(people[0], Mapping)):
        name = people[0].get("name")
        if isinstance(name, str) and name.strip():
            return name.strip()
    return None


def build_inventory_fields(
    evaluation: InventoryEvaluation,
    operator_ids: dict[str, str],
) -> dict[str, SheetCell]:
    operator_name = evaluation.plan.operator.strip()
    operator_id = operator_ids.get(operator_name)
    notice = evaluation.system_notice
    if operator_id is None:
        notice = "\n".join(filter(None, [
            notice, f"原运营：{operator_name}；负责人待分配",
        ]))
    return {
        "商品": evaluation.plan.product_name,
        "ASIN": _asin(evaluation.plan.key.asin),
        "自定义 SKU": evaluation.listing.key.client_sku,
        "运营": [{"id": operator_id}] if operator_id else None,
        f"当前月计划（{evaluation.current_month}）": _integer(evaluation.current_target),
        "当月销量": _integer(evaluation.current_month_sales),
        f"下月计划（{evaluation.next_month}）": _integer(evaluation.next_target),
        f"下下月计划（{evaluation.following_month}）": _integer(
            evaluation.following_target
        ),
        "三月计划合计": _integer(evaluation.required_stock),
        "可用库存": _integer(evaluation.listing.available_inventory),
        "在途数量": _integer(evaluation.in_transit_stock),
        "海外库存": _integer(evaluation.overseas_inventory),
        "可支撑库存": _integer(evaluation.support_stock),
        "预计缺口": _integer(evaluation.shortage),
        "预计断货日期": _beijing_midnight_ms(
            evaluation.estimated_stockout_date
        ),
        "系统提示": notice,
    }


def _unique_desired(
    evaluations: list[InventoryEvaluation],
    operator_ids: dict[str, str],
    takeover_asins: frozenset[str],
    takeover_operator_name: str,
) -> dict[tuple[str, str], dict[str, SheetCell]]:
    normalized: list[tuple[str, InventoryEvaluation]] = []
    seen_asins: set[str] = set()
    for evaluation in evaluations:
        asin = _asin(evaluation.plan.key.asin)
        if not asin:
            raise BlankDesiredAsinError("blank desired ASIN")
        if asin in seen_asins:
            raise DuplicateAsinError(f"duplicate desired ASIN: {asin}")
        seen_asins.add(asin)
        normalized.append((asin, evaluation))

    result: dict[tuple[str, str], dict[str, SheetCell]] = {}
    for asin, evaluation in normalized:
        fields = build_inventory_fields(evaluation, operator_ids)
        operator_id = _operator_key(fields)
        result[(asin, operator_id)] = fields
        if asin not in takeover_asins:
            continue
        takeover_fields = build_inventory_fields(
            replace(evaluation, plan=replace(evaluation.plan, operator=takeover_operator_name)),
            operator_ids,
        )
        takeover_id = _operator_key(takeover_fields)
        if takeover_id != operator_id:
            result[(asin, takeover_id)] = takeover_fields
    return result


def _unique_remote(
    records: list[RemoteAlertRecord],
) -> tuple[dict[tuple[str, str], RemoteAlertRecord], list[str]]:
    result: dict[tuple[str, str], RemoteAlertRecord] = {}
    blank_ids: list[str] = []
    for record in records:
        asin = _asin(record.fields.get("ASIN"))
        if not asin:
            blank_ids.append(record.record_id)
            continue
        operator_id = _operator_key(record.fields)
        key = (asin, operator_id)
        if key in result:
            raise DuplicateAsinError(f"duplicate remote ASIN and operator: {asin}")
        result[key] = record
    return result, blank_ids


def plan_inventory_sync(
    evaluations: list[InventoryEvaluation],
    remote_records: list[RemoteAlertRecord],
    now: datetime,
    operator_ids: dict[str, str],
    takeover_asins: frozenset[str] = frozenset(),
    takeover_operator_name: str = "张京涛",
) -> InventorySyncPlan:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    normalized_takeover_asins = frozenset(_asin(asin) for asin in takeover_asins)
    desired = _unique_desired(
        evaluations,
        operator_ids,
        normalized_takeover_asins,
        takeover_operator_name,
    )
    remote, blank_ids = _unique_remote(remote_records)
    timestamp = now.astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S")
    creates: list[dict[str, SheetCell]] = []
    updates: list[tuple[str, dict[str, SheetCell]]] = []

    matched_remote_keys: set[tuple[str, str]] = set()
    desired_keys_by_asin: dict[str, list[tuple[str, str]]] = {}
    for key in desired:
        desired_keys_by_asin.setdefault(key[0], []).append(key)
    remote_keys_by_asin: dict[str, list[tuple[str, str]]] = {}
    for key in remote:
        remote_keys_by_asin.setdefault(key[0], []).append(key)

    # Reserve exact matches before assigning unmatched records by name or ASIN.
    # Otherwise a reassignment could consume the takeover record's history.
    matches = {key: key for key in desired if key in remote}
    desired_names: dict[tuple[str, str], str] = {}
    for evaluation in evaluations:
        asin = _asin(evaluation.plan.key.asin)
        names = [evaluation.plan.operator.strip()]
        if asin in normalized_takeover_asins:
            names.append(takeover_operator_name)
        for name in names:
            key = (asin, operator_ids.get(name, f"unassigned:{name}"))
            desired_names[key] = name
    for key, name in desired_names.items():
        if key in matches:
            continue
        candidates = [
            candidate for candidate in remote_keys_by_asin.get(key[0], [])
            if candidate not in matches.values()
            and _remote_operator_name(remote[candidate].fields) == name
        ]
        if len(candidates) == 1:
            matches[key] = candidates[0]
    for asin, desired_keys in desired_keys_by_asin.items():
        remaining_desired = [key for key in desired_keys if key not in matches]
        remaining_remote = [
            key for key in remote_keys_by_asin.get(asin, [])
            if key not in matches.values()
        ]
        if len(remaining_desired) == len(remaining_remote) == 1:
            matches[remaining_desired[0]] = remaining_remote[0]
        elif remaining_desired and remaining_remote:
            raise InvalidRemoteOperatorError(
                f"ambiguous operator history for remote ASIN: {asin}"
            )

    for key in sorted(desired):
        asin, _operator_id = key
        business_fields = desired[key]
        remote_key = matches.get(key, key)
        existing = remote.get(remote_key)
        asin_remote_keys = remote_keys_by_asin.get(asin, [])
        if (
            existing is None
            and any(not operator_id for _, operator_id in asin_remote_keys)
        ):
            raise InvalidRemoteOperatorError(
                f"remote ASIN has no single usable operator: {asin}"
            )
        if existing is None:
            creates.append({
                **business_fields,
                "处理状态": "待处理",
                "开始预警时间": timestamp,
                "处理完成时间": None,
            })
            continue

        matched_remote_keys.add(remote_key)

        changed = {
            name: value
            for name, value in business_fields.items()
            if not _same_business_value(
                name, existing.fields.get(name), value
            )
        }
        if _is_blank(existing.fields.get("开始预警时间")):
            changed["开始预警时间"] = timestamp
        if changed:
            updates.append((existing.record_id, changed))

    stale_ids = [
        record.record_id
        for key, record in remote.items()
        if key not in matched_remote_keys
    ]
    return InventorySyncPlan(
        tuple(creates),
        tuple(updates),
        tuple(stale_ids + blank_ids),
    )
