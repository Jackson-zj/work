from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime

from app.notifier import NotificationError
from app.state_store import NotificationDelivery, StateStore


class PendingOperatorMappingError(ValueError):
    pass


class BatchNotificationError(RuntimeError):
    def __init__(self, failed: int):
        super().__init__(
            f"{failed} operator notification(s) failed"
        )
        self.failed = failed


BASE_ONLY_NOTIFICATION_MODE = "BASE_ONLY"


@dataclass(frozen=True, slots=True)
class DeliveryFailure:
    operator_name: str
    http_status: int | None
    error_code: str | None


@dataclass(frozen=True, slots=True)
class DeliveryReport:
    expected: int
    attempted: int
    sent: int
    failed: int
    skipped: int
    failures: tuple[DeliveryFailure, ...] = ()
    unassigned_count: int = 0


def build_notification_plan(
    run_id: int,
    pending_counts: Mapping[str, int],
    operator_ids: Mapping[str, str],
    test_operator: str,
    *,
    delivery_scope: str = "legacy",
) -> tuple[NotificationDelivery, ...]:
    normalized_test_operator = test_operator.strip()
    if normalized_test_operator.upper() == BASE_ONLY_NOTIFICATION_MODE:
        return ()

    names_by_id: dict[str, str] = {}
    for name, open_id in operator_ids.items():
        if open_id in names_by_id and names_by_id[open_id] != name:
            raise PendingOperatorMappingError(
                "operator ID maps to multiple names"
            )
        names_by_id[open_id] = name

    missing = sorted(set(pending_counts) - set(names_by_id))
    if missing:
        raise PendingOperatorMappingError(
            "pending operator ID has no resolved name"
        )

    target_id = (
        operator_ids.get(normalized_test_operator)
        if normalized_test_operator
        else None
    )
    return tuple(
        NotificationDelivery(
            run_id=run_id,
            operator_name=names_by_id[open_id],
            operator_open_id=open_id,
            pending_count=count,
            delivery_scope=delivery_scope,
            status=(
                "PLANNED"
                if (
                    not normalized_test_operator
                    or open_id == target_id
                )
                else "SKIPPED_TEST_MODE"
            ),
        )
        for open_id, count in sorted(pending_counts.items())
        if count > 0
    )


def execute_notification_plan(
    plan: tuple[NotificationDelivery, ...],
    notifier,
    store: StateStore,
    url: str,
    clock: Callable[[], datetime],
) -> DeliveryReport:
    sent = 0
    failures: list[DeliveryFailure] = []
    skipped = sum(
        item.status == "SKIPPED_TEST_MODE" for item in plan
    )
    for item in plan:
        if item.status != "PLANNED":
            continue
        attempted_at = clock()
        try:
            message_id = notifier.send_pending_inventory(
                item.operator_open_id,
                item.pending_count,
                url,
            )
        except NotificationError as exc:
            store.mark_notification_failed(
                item.run_id,
                item.operator_open_id,
                exc.http_status,
                exc.error_code,
                attempted_at,
                delivery_scope=item.delivery_scope,
            )
            failures.append(DeliveryFailure(
                item.operator_name,
                exc.http_status,
                exc.error_code,
            ))
            continue
        store.mark_notification_sent(
            item.run_id,
            item.operator_open_id,
            message_id,
            attempted_at,
            delivery_scope=item.delivery_scope,
        )
        sent += 1

    attempted = sent + len(failures)
    return DeliveryReport(
        expected=len(plan),
        attempted=attempted,
        sent=sent,
        failed=len(failures),
        skipped=skipped,
        failures=tuple(sorted(
            failures,
            key=lambda item: item.operator_name,
        )),
    )


def _failure_text(failure: DeliveryFailure) -> str:
    details = []
    if failure.http_status is not None:
        details.append(f"HTTP {failure.http_status}")
    if failure.error_code is not None:
        details.append(f"code {failure.error_code}")
    return " / ".join(details) or "发送失败"


def format_inventory_summary(
    shortage_count: int,
    url: str,
    report: DeliveryReport,
) -> str:
    lines = [
        "【库存预警汇总】",
        "",
        f"当前库存预警：{shortage_count} 条",
        f"待分配负责人：{report.unassigned_count} 条",
        f"应通知运营：{report.expected} 人",
        f"实际尝试：{report.attempted} 人",
        f"私聊成功：{report.sent} 人",
        f"私聊失败：{report.failed} 人",
        f"测试模式跳过：{report.skipped} 人",
    ]
    if report.failures:
        lines.extend(["", "失败明细："])
        lines.extend(
            f"- {item.operator_name}：{_failure_text(item)}"
            for item in report.failures[:20]
        )
        remaining = len(report.failures) - 20
        if remaining > 0:
            lines.append(
                f"其余 {remaining} 人请查看投递审计"
            )
    lines.extend(["", f"多维表格：{url}"])
    return "\n".join(lines)
