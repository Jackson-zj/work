from __future__ import annotations

from collections.abc import Mapping, Sequence

from app.inventory_sync import RemoteAlertRecord, unassigned_operator_name


class PendingAlertRecordError(ValueError):
    """Raised when a pending Base record has no single valid operator."""


def _is_pending_status(value: object) -> bool:
    if value == "待处理":
        return True
    return (
        isinstance(value, Sequence)
        and not isinstance(value, (str, bytes, bytearray))
        and len(value) == 1
        and value[0] == "待处理"
    )


def count_pending_by_operator(
    records: list[RemoteAlertRecord],
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for record in records:
        if not _is_pending_status(record.fields.get("处理状态")):
            continue
        if unassigned_operator_name(record.fields) is not None:
            continue
        operators = record.fields.get("运营")
        if (
            not isinstance(operators, Sequence)
            or isinstance(operators, (str, bytes, bytearray))
            or len(operators) != 1
            or not isinstance(operators[0], Mapping)
        ):
            raise PendingAlertRecordError(
                f"pending record {record.record_id} has no single operator"
            )
        raw_open_id = operators[0].get("id")
        if not isinstance(raw_open_id, str) or not raw_open_id.strip():
            raise PendingAlertRecordError(
                f"pending record {record.record_id} has no valid operator"
            )
        open_id = raw_open_id.strip()
        counts[open_id] = counts.get(open_id, 0) + 1
    return dict(sorted(counts.items()))


def count_unassigned(
    records: list[RemoteAlertRecord], *, pending_only: bool = False,
) -> int:
    return sum(
        unassigned_operator_name(record.fields) is not None
        and (not pending_only or _is_pending_status(record.fields.get("处理状态")))
        for record in records
    )
