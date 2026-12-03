import pytest

from app.inventory_sync import RemoteAlertRecord


def record(record_id, status, operators):
    return RemoteAlertRecord(record_id, {
        "处理状态": status,
        "运营": operators,
    })


@pytest.mark.parametrize("empty", [None, []])
def test_marked_unassigned_records_skip_direct_delivery_and_count_for_group(empty):
    from app.pending_alerts import count_pending_by_operator, count_unassigned

    records = [
        RemoteAlertRecord(str(i), {"处理状态": status, "运营": empty,
            "系统提示": "库存趋势提示\n原运营：袁雨彤；负责人待分配"})
        for i, status in enumerate(["待处理", ["待处理"], "已完成", "不处理"])
    ]
    records.append(record("active", "待处理", [{"id": "ou-active"}]))
    assert count_pending_by_operator(records) == {"ou-active": 1}
    assert count_unassigned(records) == 4
    assert count_unassigned(records, pending_only=True) == 2


def test_counts_only_pending_records_by_operator_open_id():
    from app.pending_alerts import count_pending_by_operator

    records = [
        record("1", "待处理", [{"id": "ou-b"}]),
        record("2", "待处理", [{"id": "ou-a"}]),
        record("3", "待处理", [{"id": "ou-b"}]),
        record("4", "已完成", [{"id": "ou-a"}]),
    ]

    assert count_pending_by_operator(records) == {
        "ou-a": 1,
        "ou-b": 2,
    }


def test_counts_base_v3_single_select_list_as_pending():
    from app.pending_alerts import count_pending_by_operator

    records = [
        record("1", ["待处理"], [{"id": "ou-dong", "name": "董婧"}]),
        record("2", ["已完成"], [{"id": "ou-dong", "name": "董婧"}]),
    ]

    assert count_pending_by_operator(records) == {"ou-dong": 1}


def test_returns_empty_when_no_record_is_pending():
    from app.pending_alerts import count_pending_by_operator

    records = [record("1", "已完成", None)]

    assert count_pending_by_operator(records) == {}


@pytest.mark.parametrize(
    "operators",
    [
        None,
        [],
        [{"id": "ou-a"}, {"id": "ou-b"}],
        [{}],
        [{"id": ""}],
        "ou-a",
    ],
)
def test_pending_record_requires_one_valid_operator(operators):
    from app.pending_alerts import (
        PendingAlertRecordError,
        count_pending_by_operator,
    )

    with pytest.raises(PendingAlertRecordError, match="pending record rec"):
        count_pending_by_operator([
            record("rec", "待处理", operators),
        ])


def test_completed_record_does_not_require_an_operator():
    from app.pending_alerts import count_pending_by_operator

    assert count_pending_by_operator([
        record("rec", "已完成", None),
    ]) == {}


def test_ignored_record_is_terminal_and_does_not_require_an_operator():
    from app.pending_alerts import count_pending_by_operator

    assert count_pending_by_operator([
        record("rec", "不处理", None),
    ]) == {}
