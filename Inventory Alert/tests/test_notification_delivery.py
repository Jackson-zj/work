from datetime import UTC, datetime

import pytest


NOW = datetime(2026, 7, 24, 9, tzinfo=UTC)


def test_builds_complete_plan_with_names_and_counts():
    from app.notification_delivery import build_notification_plan

    plan = build_notification_plan(
        run_id=31,
        pending_counts={"ou-b": 2, "ou-a": 3},
        operator_ids={"张三": "ou-a", "李四": "ou-b"},
        test_operator="",
    )

    assert [
        (
            item.operator_name,
            item.operator_open_id,
            item.pending_count,
            item.status,
        )
        for item in plan
    ] == [
        ("张三", "ou-a", 3, "PLANNED"),
        ("李四", "ou-b", 2, "PLANNED"),
    ]


def test_test_mode_records_non_target_operators_as_skipped():
    from app.notification_delivery import build_notification_plan

    plan = build_notification_plan(
        31,
        {"ou-dong": 8, "ou-other": 4},
        {"董婧": "ou-dong", "其他": "ou-other"},
        "董婧",
    )

    assert [item.status for item in plan] == [
        "PLANNED", "SKIPPED_TEST_MODE"
    ]


def test_test_operator_without_pending_rows_skips_everyone():
    from app.notification_delivery import build_notification_plan

    plan = build_notification_plan(
        31,
        {"ou-other": 4},
        {"董婧": "ou-dong", "其他": "ou-other"},
        "董婧",
    )

    assert [item.status for item in plan] == [
        "SKIPPED_TEST_MODE"
    ]


def test_base_only_mode_creates_no_operator_deliveries():
    from app.notification_delivery import build_notification_plan

    plan = build_notification_plan(
        31,
        {"ou-a": 3},
        {"张三": "ou-a"},
        " BASE_ONLY ",
    )

    assert plan == ()


def test_unknown_pending_open_id_fails_before_delivery():
    from app.notification_delivery import (
        PendingOperatorMappingError,
        build_notification_plan,
    )

    with pytest.raises(PendingOperatorMappingError):
        build_notification_plan(
            31,
            {"ou-unknown": 1},
            {"张三": "ou-a"},
            "",
        )


class FakeNotifier:
    def __init__(self, failures=()):
        self.failures = set(failures)
        self.calls = []

    def send_pending_inventory(self, open_id, count, url):
        self.calls.append((open_id, count, url))
        if open_id in self.failures:
            from app.notifier import NotificationError

            raise NotificationError(
                "safe failure",
                operation="send_direct_message",
                http_status=400,
                error_code="230013",
            )
        return f"om-{open_id}"


def build_two_person_plan(run_id):
    from app.notification_delivery import build_notification_plan

    return build_notification_plan(
        run_id,
        {"ou-a": 2, "ou-b": 3},
        {"张三": "ou-a", "李四": "ou-b"},
        "",
    )


def make_store(tmp_path):
    from app.state_store import StateStore

    store = StateStore(tmp_path / "state.db")
    run_id = store.start_run(NOW)
    plan = build_two_person_plan(run_id)
    store.create_notification_deliveries(plan)
    return store, run_id, plan


def test_batch_continues_after_one_recipient_fails(tmp_path):
    from app.notification_delivery import execute_notification_plan

    store, run_id, plan = make_store(tmp_path)
    notifier = FakeNotifier(failures={"ou-a"})

    report = execute_notification_plan(
        plan, notifier, store, "https://example.test/base",
        lambda: NOW,
    )

    assert notifier.calls == [
        ("ou-a", 2, "https://example.test/base"),
        ("ou-b", 3, "https://example.test/base"),
    ]
    assert (report.expected, report.attempted, report.sent) == (2, 2, 1)
    assert (report.failed, report.skipped) == (1, 0)
    rows = store.get_notification_deliveries(run_id)
    assert [row.status for row in rows] == ["FAILED", "SENT"]
    assert rows[1].message_id == "om-ou-b"


def test_batch_does_not_call_skipped_recipient(tmp_path):
    from app.notification_delivery import (
        build_notification_plan,
        execute_notification_plan,
    )
    from app.state_store import StateStore

    store = StateStore(tmp_path / "state.db")
    run_id = store.start_run(NOW)
    plan = build_notification_plan(
        run_id,
        {"ou-dong": 8, "ou-other": 4},
        {"董婧": "ou-dong", "其他": "ou-other"},
        "董婧",
    )
    store.create_notification_deliveries(plan)
    notifier = FakeNotifier()

    report = execute_notification_plan(
        plan, notifier, store, "https://example.test/base",
        lambda: NOW,
    )

    assert [call[0] for call in notifier.calls] == ["ou-dong"]
    assert (report.sent, report.failed, report.skipped) == (1, 0, 1)


def test_group_summary_contains_counts_failures_limit_and_base_link():
    from app.notification_delivery import (
        DeliveryFailure,
        DeliveryReport,
        format_inventory_summary,
    )

    failures = tuple(
        DeliveryFailure(
            f"运营{i:02d}",
            400,
            "230013",
        )
        for i in range(21)
    )
    report = DeliveryReport(22, 22, 1, 21, 0, failures)

    text = format_inventory_summary(
        207, "https://example.test/base", report
    )

    assert "当前库存预警：207 条" in text
    assert "应通知运营：22 人" in text
    assert "实际尝试：22 人" in text
    assert "私聊成功：1 人" in text
    assert "私聊失败：21 人" in text
    assert "测试模式跳过：0 人" in text
    assert text.count("HTTP 400 / code 230013") == 20
    assert "其余 1 人请查看投递审计" in text
    assert "https://example.test/base" in text


def test_success_summary_does_not_list_operator_names():
    from app.notification_delivery import (
        DeliveryReport,
        format_inventory_summary,
    )

    text = format_inventory_summary(
        8,
        "https://example.test/base",
        DeliveryReport(1, 1, 1, 0, 0),
    )

    assert "失败明细" not in text
