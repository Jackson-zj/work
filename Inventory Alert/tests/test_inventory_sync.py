from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, tzinfo
from decimal import Decimal
import gc
import json

import pytest

from app.models import InventoryEvaluation, ListingStock, ProductKey, SalesPlan


NOW = datetime(2026, 8, 1, 1, 2, 3, tzinfo=UTC)


@pytest.mark.parametrize("takeover", [False, True])
def test_departure_and_reassignment_preserve_original_record_and_workflow(takeover):
    from app.inventory_sync import RemoteAlertRecord, plan_inventory_sync, to_jsonable

    asins = frozenset({"B001"}) if takeover else frozenset()
    ids = {"张三": "ou-zhang", "张京涛": "ou-takeover"}
    initial = plan_inventory_sync([evaluation()], [], NOW, ids, asins)
    remote = [RemoteAlertRecord(f"rec-{i}", {
        **to_jsonable(fields), "处理状态": "已完成", "备注": f"note-{i}",
        "处理完成时间": "2026-08-01 08:00:00",
    }) for i, fields in enumerate(initial.creates)]
    departed = plan_inventory_sync([evaluation()], remote, NOW, {"张京涛": "ou-takeover"}, asins)
    assert not departed.creates and not departed.delete_record_ids
    assert len(departed.updates) == 1
    record_id, changed = departed.updates[0]
    assert changed["运营"] is None
    assert changed["系统提示"] == "库存趋势提示\n原运营：张三；负责人待分配"
    assert not set(changed) & {"处理状态", "备注", "处理完成时间", "开始预警时间"}
    remote = [RemoteAlertRecord(r.record_id, {**r.fields, **to_jsonable(changed)}) if r.record_id == record_id else r for r in remote]
    assert not plan_inventory_sync([evaluation()], remote, NOW, {"张京涛": "ou-takeover"}, asins).updates
    reassigned = plan_inventory_sync([evaluation()], remote, NOW, {**ids, "张三": "ou-new"}, asins)
    assert not reassigned.creates and not reassigned.delete_record_ids
    assert reassigned.updates == ((record_id, {"运营": [{"id": "ou-new"}], "系统提示": "库存趋势提示"}),)


def test_both_original_and_takeover_unassigned_remain_distinct_and_stable():
    from app.inventory_sync import RemoteAlertRecord, plan_inventory_sync, to_jsonable

    asins = frozenset({"B001"})
    initial = plan_inventory_sync([evaluation()], [], NOW, {}, asins)
    assert len(initial.creates) == 2
    assert all(f["运营"] is None for f in initial.creates)
    assert {f["系统提示"] for f in initial.creates} == {
        "库存趋势提示\n原运营：张三；负责人待分配",
        "库存趋势提示\n原运营：张京涛；负责人待分配",
    }
    remote = [RemoteAlertRecord(str(i), to_jsonable(f)) for i, f in enumerate(initial.creates)]
    repeated = plan_inventory_sync([evaluation()], remote, NOW, {}, asins)
    assert not repeated.creates and not repeated.updates and not repeated.delete_record_ids
    recovered = plan_inventory_sync([evaluation()], remote, NOW,
                                    {"张三": "ou-restored", "张京涛": "ou-takeover"}, asins)
    assert not recovered.creates and not recovered.delete_record_ids
    assert len(recovered.updates) == 2
    for record_id, fields in recovered.updates:
        previous_name = remote[int(record_id)].fields["系统提示"].split("原运营：")[1].split("；")[0]
        expected = {"张三": "ou-restored", "张京涛": "ou-takeover"}[previous_name]
        assert fields["运营"] == [{"id": expected}]
        assert fields["系统提示"] == "库存趋势提示"


@pytest.mark.parametrize("include_names", [True, False])
def test_both_operators_departing_never_delete_existing_history(include_names):
    from app.inventory_sync import RemoteAlertRecord, plan_inventory_sync, to_jsonable, InvalidRemoteOperatorError

    asins = frozenset({"B001"})
    ids = {"张三": "ou-original", "张京涛": "ou-takeover"}
    initial = plan_inventory_sync([evaluation()], [], NOW, ids, asins)
    remote = []
    for i, fields in enumerate(initial.creates):
        fields = to_jsonable(fields)
        if include_names:
            fields["运营"][0]["name"] = next(name for name, value in ids.items() if value == fields["运营"][0]["id"])
        remote.append(RemoteAlertRecord(str(i), fields))
    if not include_names:
        with pytest.raises(InvalidRemoteOperatorError, match="ambiguous"):
            plan_inventory_sync([evaluation()], remote, NOW, {}, asins)
        return
    departed = plan_inventory_sync([evaluation()], remote, NOW, {}, asins)
    assert not departed.creates and not departed.delete_record_ids
    assert len(departed.updates) == 2
    for record_id, fields in departed.updates:
        name = remote[int(record_id)].fields["运营"][0]["name"]
        assert fields["系统提示"] == f"库存趋势提示\n原运营：{name}；负责人待分配"


def evaluation(
    asin: str = "B001",
    shortage: str = "80",
    current_month_sales: str = "35",
) -> InventoryEvaluation:
    plan = SalesPlan(
        ProductKey(asin, "PLAN"),
        "张三",
        "商品",
        {"2026-08": Decimal("100"), "2026-09": Decimal("60")},
        (3,),
    )
    listing = ListingStock(
        ProductKey(asin, "API-SKU"),
        1,
        9,
        "Amazon-US",
        Decimal("50"),
        Decimal("20"),
        Decimal("10"),
    )
    return InventoryEvaluation(
        plan,
        listing,
        "2026-08",
        "2026-09",
        Decimal("100"),
        Decimal("60"),
        Decimal("160"),
        Decimal("80"),
        Decimal(shortage),
        Decimal(current_month_sales),
        Decimal("12"),
        Decimal("30"),
        date(2026, 8, 17),
        "库存趋势提示",
    )


def test_new_asin_initializes_processing_fields():
    from app.inventory_sync import plan_inventory_sync

    plan = plan_inventory_sync([evaluation()], [], NOW, {"张三": "ou-zhang"})

    assert plan.updates == ()
    assert plan.delete_record_ids == ()
    assert plan.creates[0]["ASIN"] == "B001"
    assert plan.creates[0]["海外库存"] == 12
    assert plan.creates[0]["在途数量"] == 30
    assert plan.creates[0]["预计断货日期"] == 1786896000000
    assert plan.creates[0]["系统提示"] == "库存趋势提示"
    assert "运输途中" not in plan.creates[0]
    assert "采购中" not in plan.creates[0]
    assert plan.creates[0]["处理状态"] == "待处理"
    assert plan.creates[0]["运营"] == [{"id": "ou-zhang"}]
    assert plan.creates[0]["当月销量"] == 35
    assert plan.creates[0]["开始预警时间"] == "2026-08-01 09:02:03"
    assert plan.creates[0]["处理完成时间"] is None


def test_takeover_asin_creates_original_and_zhang_jingtao_records():
    from app.inventory_sync import plan_inventory_sync

    plan = plan_inventory_sync(
        [evaluation()],
        [],
        NOW,
        {"张三": "ou-original", "张京涛": "ou-zhangj"},
        takeover_asins=frozenset({" b001 "}),
    )

    assert [record["运营"] for record in plan.creates] == [
        [{"id": "ou-original"}],
        [{"id": "ou-zhangj"}],
    ]
    assert [record["ASIN"] for record in plan.creates] == ["B001", "B001"]


def test_non_takeover_asin_creates_only_original_record():
    from app.inventory_sync import plan_inventory_sync

    plan = plan_inventory_sync(
        [evaluation()],
        [],
        NOW,
        {"张三": "ou-original", "张京涛": "ou-zhangj"},
        takeover_asins=frozenset({"B999"}),
    )

    assert [record["运营"] for record in plan.creates] == [
        [{"id": "ou-original"}],
    ]


def test_takeover_asin_owned_by_zhang_jingtao_is_not_duplicated():
    from app.inventory_sync import plan_inventory_sync

    desired = replace(
        evaluation(),
        plan=replace(evaluation().plan, operator="张京涛"),
    )

    plan = plan_inventory_sync(
        [desired],
        [],
        NOW,
        {"张京涛": "ou-zhangj"},
        takeover_asins=frozenset({"B001"}),
    )

    assert len(plan.creates) == 1
    assert plan.creates[0]["运营"] == [{"id": "ou-zhangj"}]


def test_takeover_records_with_same_asin_match_by_operator():
    from app.inventory_sync import RemoteAlertRecord, plan_inventory_sync

    original = matching_remote_fields([{"id": "ou-original"}])
    original["预计缺口"] = 1
    takeover = matching_remote_fields([{"id": "ou-zhangj"}])
    takeover["预计缺口"] = 2

    plan = plan_inventory_sync(
        [evaluation()],
        [
            RemoteAlertRecord("original", original),
            RemoteAlertRecord("takeover", takeover),
        ],
        NOW,
        {"张三": "ou-original", "张京涛": "ou-zhangj"},
        takeover_asins=frozenset({"B001"}),
    )

    assert plan.creates == ()
    assert plan.delete_record_ids == ()
    assert [(record_id, fields["预计缺口"]) for record_id, fields in plan.updates] == [
        ("original", 80),
        ("takeover", 80),
    ]


def test_deletes_all_records_for_stale_asin():
    from app.inventory_sync import RemoteAlertRecord, plan_inventory_sync

    plan = plan_inventory_sync(
        [],
        [
            RemoteAlertRecord("original", {
                "ASIN": "B001", "运营": [{"id": "ou-original"}],
            }),
            RemoteAlertRecord("takeover", {
                "ASIN": "B001", "运营": [{"id": "ou-zhangj"}],
            }),
        ],
        NOW,
        {},
        takeover_asins=frozenset({"B001"}),
    )

    assert plan.delete_record_ids == ("original", "takeover")


def test_removes_takeover_copy_when_asin_leaves_takeover_file():
    from app.inventory_sync import RemoteAlertRecord, plan_inventory_sync

    original = matching_remote_fields([{"id": "ou-original"}])
    takeover = matching_remote_fields([{"id": "ou-zhangj"}])

    plan = plan_inventory_sync(
        [evaluation()],
        [
            RemoteAlertRecord("original", original),
            RemoteAlertRecord("takeover", takeover),
        ],
        NOW,
        {"张三": "ou-original"},
        takeover_asins=frozenset(),
    )

    assert plan.creates == ()
    assert plan.updates == ()
    assert plan.delete_record_ids == ("takeover",)


def test_matching_asin_updates_business_fields_but_preserves_process_fields():
    from app.inventory_sync import RemoteAlertRecord, plan_inventory_sync

    remote = RemoteAlertRecord("rec1", {
        "ASIN": " b001 ",
        "预计缺口": 10,
        "处理状态": "已完成",
        "开始预警时间": "2026-07-20 08:00:00",
        "处理完成时间": "2026-07-21 12:00:00",
        "备注": "供应商已确认暂不补货",
    })

    plan = plan_inventory_sync(
        [evaluation()], [remote], NOW, {"张三": "ou-zhang"},
    )

    assert plan.creates == ()
    assert plan.delete_record_ids == ()
    record_id, fields = plan.updates[0]
    assert record_id == "rec1"
    assert fields["预计缺口"] == 80
    assert "处理状态" not in fields
    assert "开始预警时间" not in fields
    assert "处理完成时间" not in fields
    assert "备注" not in fields


def test_clears_stale_stockout_date_and_system_notice_without_user_remark():
    from app.inventory_sync import RemoteAlertRecord, plan_inventory_sync

    desired = replace(
        evaluation(),
        estimated_stockout_date=None,
        system_notice="",
    )
    remote_fields = matching_remote_fields([
        {"id": "ou-zhang", "name": "张三"}
    ])
    remote_fields["备注"] = "用户填写的补货说明"

    fields = plan_inventory_sync(
        [desired],
        [RemoteAlertRecord("rec1", remote_fields)],
        NOW,
        {"张三": "ou-zhang"},
    ).updates[0][1]

    assert fields == {
        "预计断货日期": None,
        "系统提示": "",
    }
    assert "备注" not in fields


def test_blank_start_time_is_filled_without_touching_other_process_fields():
    from app.inventory_sync import RemoteAlertRecord, plan_inventory_sync

    remote = RemoteAlertRecord("rec1", {
        "ASIN": "B001",
        "处理状态": "已完成",
        "开始预警时间": None,
        "处理完成时间": "2026-07-21 12:00:00",
    })

    fields = plan_inventory_sync(
        [evaluation()], [remote], NOW, {"张三": "ou-zhang"},
    ).updates[0][1]

    assert fields["开始预警时间"] == "2026-08-01 09:02:03"
    assert "处理状态" not in fields
    assert "处理完成时间" not in fields


def test_unmatched_and_blank_remote_asins_are_deleted_regardless_of_status():
    from app.inventory_sync import RemoteAlertRecord, plan_inventory_sync

    remote = [
        RemoteAlertRecord("keep", {"ASIN": "B001", "处理状态": "待处理"}),
        RemoteAlertRecord("stale", {"ASIN": "B002", "处理状态": "已完成"}),
        RemoteAlertRecord("blank", {"ASIN": "", "处理状态": "待处理"}),
    ]

    plan = plan_inventory_sync(
        [evaluation()], remote, NOW, {"张三": "ou-zhang"},
    )

    assert plan.delete_record_ids == ("stale", "blank")


@pytest.mark.parametrize("side", ["desired", "remote"])
def test_duplicate_asin_aborts_before_a_plan_is_returned(side):
    from app.inventory_sync import DuplicateAsinError, RemoteAlertRecord, plan_inventory_sync

    evaluations = [evaluation("B001"), evaluation(" b001 ")] if side == "desired" else [evaluation()]
    remote = (
        [RemoteAlertRecord("one", {"ASIN": "B001"}), RemoteAlertRecord("two", {"ASIN": "b001"})]
        if side == "remote" else []
    )

    with pytest.raises(DuplicateAsinError, match="B001"):
        plan_inventory_sync(
            evaluations, remote, NOW, {"张三": "ou-zhang"},
        )


def test_duplicate_desired_asin_is_rejected_before_operator_lookup():
    from app.inventory_sync import DuplicateAsinError, plan_inventory_sync

    with pytest.raises(DuplicateAsinError, match="B001"):
        plan_inventory_sync(
            [evaluation("B001"), evaluation(" b001 ")], [], NOW, {},
        )


@pytest.mark.parametrize("asin", ["", "   "])
def test_blank_desired_asin_is_rejected(asin):
    from app.inventory_sync import BlankDesiredAsinError, plan_inventory_sync

    with pytest.raises(BlankDesiredAsinError, match="blank desired ASIN"):
        plan_inventory_sync(
            [evaluation(asin)], [], NOW, {"张三": "ou-zhang"},
        )


def test_blank_desired_asin_is_rejected_before_operator_lookup():
    from app.inventory_sync import BlankDesiredAsinError, plan_inventory_sync

    with pytest.raises(BlankDesiredAsinError, match="blank desired ASIN"):
        plan_inventory_sync([evaluation(" ")], [], NOW, {})


class NoOffsetTimezone(tzinfo):
    def utcoffset(self, dt):
        return None

    def dst(self, dt):
        return None


@pytest.mark.parametrize(
    "now",
    [
        datetime(2026, 8, 1, 1, 2, 3),
        datetime(2026, 8, 1, 1, 2, 3, tzinfo=NoOffsetTimezone()),
    ],
)
def test_naive_or_offsetless_now_is_rejected(now):
    from app.inventory_sync import plan_inventory_sync

    with pytest.raises(ValueError, match="timezone-aware"):
        plan_inventory_sync([evaluation()], [], now, {"张三": "ou-zhang"})


def test_plan_payloads_are_deeply_immutable_but_keep_base_user_shape():
    from app.inventory_sync import plan_inventory_sync, to_jsonable

    plan = plan_inventory_sync([evaluation()], [], NOW, {"张三": "ou-zhang"})
    fields = plan.creates[0]

    assert fields["运营"] == [{"id": "ou-zhang"}]
    assert json.loads(json.dumps(to_jsonable(fields)))["运营"] == [{"id": "ou-zhang"}]
    with pytest.raises(TypeError):
        fields["ASIN"] = "B002"
    with pytest.raises((AttributeError, TypeError)):
        fields.update({"ASIN": "B002"})
    with pytest.raises((AttributeError, TypeError)):
        fields["运营"].append({"id": "ou-other"})
    with pytest.raises(TypeError):
        fields["运营"][0]["id"] = "ou-other"


def test_plan_fields_reject_unbound_dict_mutation():
    from app.inventory_sync import plan_inventory_sync

    fields = plan_inventory_sync(
        [evaluation()], [], NOW, {"张三": "ou-zhang"},
    ).creates[0]

    with pytest.raises(TypeError):
        dict.__setitem__(fields, "ASIN", "B002")


def test_operator_cell_rejects_unbound_list_mutation():
    from app.inventory_sync import plan_inventory_sync

    operators = plan_inventory_sync(
        [evaluation()], [], NOW, {"张三": "ou-zhang"},
    ).creates[0]["运营"]

    with pytest.raises(TypeError):
        list.append(operators, {"id": "ou-other"})


def test_operator_entry_rejects_unbound_dict_mutation():
    from app.inventory_sync import plan_inventory_sync

    operator = plan_inventory_sync(
        [evaluation()], [], NOW, {"张三": "ou-zhang"},
    ).creates[0]["运营"][0]

    with pytest.raises(TypeError):
        dict.__setitem__(operator, "id", "ou-other")


def test_operator_cell_rejects_internal_attribute_reassignment():
    from app.inventory_sync import plan_inventory_sync

    operators = plan_inventory_sync(
        [evaluation()], [], NOW, {"张三": "ou-zhang"},
    ).creates[0]["运营"]

    with pytest.raises(AttributeError):
        operators._items = ()
    assert operators == [{"id": "ou-zhang"}]


def test_plan_payload_has_no_mutable_mapping_or_sequence_backing_containers():
    from app.inventory_sync import plan_inventory_sync

    fields = plan_inventory_sync(
        [evaluation()], [], NOW, {"张三": "ou-zhang"},
    ).creates[0]

    def walk(value):
        yield value
        if isinstance(value, Mapping):
            for item in value.values():
                yield from walk(item)
        elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
            for item in value:
                yield from walk(item)

    assert all(
        not isinstance(referent, (dict, list))
        for value in walk(fields)
        for referent in gc.get_referents(value)
    )


def test_plan_fields_use_mapping_key_membership_for_any_probe_type():
    from app.inventory_sync import plan_inventory_sync

    fields = plan_inventory_sync(
        [evaluation()], [], NOW, {"张三": "ou-zhang"},
    ).creates[0]

    assert "ASIN" in fields
    assert "missing" not in fields
    assert [] not in fields


def test_immutable_container_equality_and_inequality_match_dict_and_list_values():
    from app.inventory_sync import plan_inventory_sync

    fields = plan_inventory_sync(
        [evaluation()], [], NOW, {"张三": "ou-zhang"},
    ).creates[0]
    expected_fields = dict(fields)
    operators = fields["运营"]
    expected_operators = [{"id": "ou-zhang"}]

    assert fields == expected_fields
    assert not fields != expected_fields
    assert operators == expected_operators
    assert not operators != expected_operators


def test_to_jsonable_returns_fresh_json_payload_without_aliasing_plan_values():
    from app.inventory_sync import plan_inventory_sync, to_jsonable

    plan = plan_inventory_sync([evaluation()], [], NOW, {"张三": "ou-zhang"})
    payload = to_jsonable(plan.creates[0])

    assert isinstance(payload, dict)
    assert isinstance(payload["运营"], list)
    assert json.loads(json.dumps(payload))["运营"] == [{"id": "ou-zhang"}]
    payload["运营"][0]["id"] = "ou-other"
    assert plan.creates[0]["运营"] == [{"id": "ou-zhang"}]


def test_plan_copies_source_payload_before_freezing():
    from app.inventory_sync import InventorySyncPlan

    source_fields = {"运营": [{"id": "ou-zhang"}]}
    plan = InventorySyncPlan((source_fields,), (), ())
    source_fields["运营"][0]["id"] = "ou-other"

    assert plan.creates[0]["运营"] == [{"id": "ou-zhang"}]


def test_plan_ordering_is_stable_by_asin_with_stale_records_before_blank_records():
    from app.inventory_sync import RemoteAlertRecord, plan_inventory_sync

    plan = plan_inventory_sync(
        [evaluation("B002"), evaluation("B001")],
        [
            RemoteAlertRecord("blank", {"ASIN": None}),
            RemoteAlertRecord("stale-2", {"ASIN": "B004"}),
            RemoteAlertRecord("stale-1", {"ASIN": "B003"}),
        ],
        NOW,
        {"张三": "ou-zhang"},
    )

    assert tuple(fields["ASIN"] for fields in plan.creates) == ("B001", "B002")
    assert plan.delete_record_ids == ("stale-2", "stale-1", "blank")


def matching_remote_fields(operator):
    from app.inventory_sync import build_inventory_fields

    fields = build_inventory_fields(evaluation(), {"张三": "ou-zhang"})
    return {
        **fields,
        "运营": operator,
        "开始预警时间": "2026-07-20 08:00:00",
    }


@pytest.mark.parametrize(
    "remote_operator",
    [
        [{"id": "ou-zhang", "name": "张三", "email": "masked@example.test"}],
        ["ou-zhang"],
    ],
)
def test_matching_operator_id_ignores_remote_display_attributes(
    remote_operator,
):
    from app.inventory_sync import RemoteAlertRecord, plan_inventory_sync

    remote = RemoteAlertRecord(
        "rec1", matching_remote_fields(remote_operator)
    )

    plan = plan_inventory_sync(
        [evaluation()], [remote], NOW, {"张三": "ou-zhang"}
    )

    assert plan.updates == ()


@pytest.mark.parametrize(
    "remote_operator",
    [
        [{"id": "ou-other", "name": "其他人"}],
        [],
        [{"name": "缺少 ID"}],
    ],
)
def test_changed_or_invalid_operator_still_updates(remote_operator):
    from app.inventory_sync import RemoteAlertRecord, plan_inventory_sync

    remote = RemoteAlertRecord(
        "rec1", matching_remote_fields(remote_operator)
    )

    plan = plan_inventory_sync(
        [evaluation()], [remote], NOW, {"张三": "ou-zhang"}
    )

    assert plan.updates == (
        ("rec1", {"运营": [{"id": "ou-zhang"}]}),
    )


def test_matching_operator_id_does_not_hide_other_business_changes():
    from app.inventory_sync import RemoteAlertRecord, plan_inventory_sync

    fields = matching_remote_fields([
        {"id": "ou-zhang", "name": "张三"}
    ])
    fields["预计缺口"] = 79

    plan = plan_inventory_sync(
        [evaluation()],
        [RemoteAlertRecord("rec1", fields)],
        NOW,
        {"张三": "ou-zhang"},
    )

    assert plan.updates == (("rec1", {"预计缺口": 80}),)
