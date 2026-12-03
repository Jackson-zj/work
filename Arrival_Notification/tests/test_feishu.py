import json
from datetime import datetime
from pathlib import Path

import pytest

from arrival_notification.config import NotificationConfig
from arrival_notification.lark_cli import LarkCli, LarkCliError
from arrival_notification.models import BaseRecord, FeishuResource, OrderDetail, OrderLine
from arrival_notification.notifications import build_group_card, build_operator_card, notify_operators
from arrival_notification.reconcile import ChangeSet, deduplicate_records, plan_base_changes


NOW = datetime(2026, 8, 4, 9)


class Result:
    def __init__(self, code, out, err=""): self.returncode=code; self.stdout=out; self.stderr=err


@pytest.mark.parametrize("raw", [
    "2026-05-20 11:29:57",
    "2026-05-20T11:29:57+08:00",
    "2026-05-20T03:29:57+00:00",
])
def test_lark_datetime_normalizes_equivalent_values_to_shanghai_local_time(raw):
    assert LarkCli._local_datetime(raw) == datetime(2026, 5, 20, 11, 29, 57)


def test_list_records_normalizes_all_datetime_fields_before_reconciliation():
    class FakeLark(LarkCli):
        def __init__(self): pass
        def run(self, args, **kwargs):
            return {"records": [{
                "record_id": "rec_1",
                "fields": {
                    "系统订单号": "ORDER-1",
                    "建单时间": "2026-05-20T11:29:57+08:00",
                    "修改时间": "2026-05-20T03:29:57+00:00",
                    "处理时间": "2026-05-20T11:29:57+08:00",
                },
            }], "has_more": False}

    row = FakeLark().list_records(FeishuResource("app", "table", "https://base"))[0]

    expected = datetime(2026, 5, 20, 11, 29, 57)
    assert row.add_time == expected
    assert row.update_time == expected
    assert row.handled_at == expected
    assert row.add_time.tzinfo is None


def test_cmd_launcher_uses_node_entry_and_preserves_card_json(tmp_path: Path):
    cmd = tmp_path / "lark-cli.cmd"
    cmd.write_text("@echo off", encoding="utf-8")
    entry = tmp_path / "node_modules" / "@larksuite" / "cli" / "scripts" / "run.js"
    entry.parent.mkdir(parents=True)
    entry.write_text("", encoding="utf-8")
    calls = []

    def runner(args, **kwargs):
        calls.append(args)
        return Result(0, '{"ok":true,"data":{}}')

    card = {"body": {"elements": [{"tag": "markdown", "content": "<font>1</font>"}]}}
    LarkCli(str(cmd), runner=runner, node_finder=lambda _: "C:/node/node.exe").send_private_card(
        "ou_test", card
    )

    assert calls[0][:2] == ["C:/node/node.exe", str(entry)]
    content = calls[0][calls[0].index("--content") + 1]
    assert json.loads(content) == card
    assert "<font>1</font>" in content


def test_non_cmd_executable_is_invoked_directly():
    calls = []

    def runner(args, **kwargs):
        calls.append(args)
        return Result(0, '{"ok":true,"data":{}}')

    LarkCli("/usr/local/bin/lark-cli", runner=runner).run(["base", "+record-list"])

    assert calls[0][0] == "/usr/local/bin/lark-cli"


def test_cmd_launcher_rejects_missing_node_entry(tmp_path: Path):
    cmd = tmp_path / "lark-cli.cmd"
    cmd.write_text("@echo off", encoding="utf-8")
    cli = LarkCli(str(cmd), node_finder=lambda _: "C:/node/node.exe")

    with pytest.raises(LarkCliError, match="lark-cli Node entry unavailable"):
        cli.run(["base", "+record-list"])


def test_cli_requires_ok_true():
    cli = LarkCli("lark-cli.cmd", runner=lambda *a, **k: Result(0, '{"ok":false,"error":{"message":"denied"}}'))
    with pytest.raises(LarkCliError, match="denied"):
        cli.run(["base", "+record-list"])


def test_cli_decodes_node_output_as_utf8():
    captured = {}
    def runner(*args, **kwargs):
        captured.update(kwargs)
        return Result(0, '{"ok":true,"data":{"name":"到货提醒"}}')

    data = LarkCli("lark-cli.cmd", runner=runner).run(["base", "+base-get"])

    assert data["name"] == "到货提醒"
    assert captured["encoding"] == "utf-8"


def test_find_existing_base_uses_newest_exact_match():
    class FakeLark(LarkCli):
        def __init__(self): pass
        def run(self, args, **kwargs):
            if args[:3] == ["drive", "files", "list"]:
                return {"files": [
                    {"name":"到货提醒","type":"bitable","token":"old","url":"https://old","created_time":"1"},
                    {"name":"到货提醒","type":"bitable","token":"new","url":"https://new","created_time":"2"},
                ]}
            return {"tables":[{"id":"tbl_new","name":"到货提醒"}]}

    resource = FakeLark().find_existing_base("到货提醒", "到货提醒")

    assert (resource.app_token, resource.table_id, resource.base_url) == ("new", "tbl_new", "https://new")


def test_create_base_defines_single_user_operator_field():
    calls = []
    def runner(args, **kwargs):
        calls.append(args)
        return Result(0, '{"ok":true,"data":{}}')

    LarkCli("lark-cli.cmd", runner=runner).create_base("base", "table")

    fields = json.loads(calls[0][calls[0].index("--fields") + 1])
    operator = next(field for field in fields if field["name"] == "运营")
    assert operator == {"name": "运营", "type": "user", "multiple": False}


def test_create_base_places_text_composable_quantity_after_description():
    calls = []

    def runner(args, **kwargs):
        calls.append(args)
        return Result(0, '{"ok":true,"data":{}}')

    LarkCli("lark-cli.cmd", runner=runner).create_base("base", "table")

    fields = json.loads(calls[0][calls[0].index("--fields") + 1])
    names = [field["name"] for field in fields]
    description_index = names.index("订单备注")
    assert fields[description_index + 1] == {"name": "可组合数量", "type": "text"}


def test_ensure_composable_quantity_field_creates_only_when_missing():
    class FakeLark(LarkCli):
        def __init__(self, existing):
            self.existing = existing
            self.calls = []

        def run(self, args, **kwargs):
            self.calls.append(args)
            if "+field-list" in args:
                return {"items": self.existing}
            return {}

    resource = FeishuResource("app", "table", "url")
    missing = FakeLark([
        {"field_id": "fld_order", "name": "系统订单号", "type": "text"},
        {"field_id": "fld_desc", "name": "订单备注", "type": "text"},
    ])
    missing.ensure_composable_quantity_field(resource)
    create_call = next(call for call in missing.calls if "+field-create" in call)
    assert json.loads(create_call[create_call.index("--json") + 1]) == {
        "name": "可组合数量", "type": "text",
    }

    present = FakeLark([
        {"field_id": "fld_quantity", "name": "可组合数量", "type": "text"},
    ])
    present.ensure_composable_quantity_field(resource)
    assert not any("+field-create" in call or "+field-update" in call for call in present.calls)

    numeric = FakeLark([
        {"field_id": "fld_quantity", "name": "可组合数量", "type": "number"},
    ])
    numeric.ensure_composable_quantity_field(resource)
    update_call = next(call for call in numeric.calls if "+field-update" in call)
    assert update_call[update_call.index("--field-id") + 1] == "fld_quantity"
    assert json.loads(update_call[update_call.index("--json") + 1]) == {
        "name": "可组合数量", "type": "text",
    }
    assert "--yes" in update_call


def test_record_payload_formats_available_and_required_quantity():
    row = BaseRecord(
        "rec", "ORDER", "desc", "A", NOW, NOW,
        composable_quantity=50, required_quantity=100,
    )

    payload = LarkCli._fields(row, {"A": "ou_a"})

    assert payload["可组合数量"] == "50/100"


def test_apply_changes_batches_create_and_update_payloads():
    calls = []
    def runner(args, **kwargs):
        calls.append(args)
        return Result(0, '{"ok":true,"data":{}}')
    lark = LarkCli("lark-cli.cmd", runner=runner)
    create = BaseRecord("", "NEW", "desc", "A", NOW, NOW)
    update = BaseRecord("rec_keep", "KEEP", "desc", "A", NOW, NOW)
    changes = ChangeSet([create], [update], [], {})

    lark.apply_changes(
        FeishuResource("app", "table", "https://base"), changes, {"A": "ou_a"}
    )

    create_call = next(call for call in calls if "+record-batch-create" in call)
    update_call = next(call for call in calls if "+record-batch-update" in call)
    create_payload = json.loads(create_call[create_call.index("--json") + 1])
    update_payload = json.loads(update_call[update_call.index("--json") + 1])

    assert create_payload["fields"] == [
        "系统订单号", "订单备注", "可组合数量", "运营",
        "建单时间", "修改时间", "处理状态", "备注", "处理时间",
    ]
    assert create_payload["rows"] == [[
        "NEW", "desc", "0/0", [{"id": "ou_a"}],
        "2026-08-04 09:00:00", "2026-08-04 09:00:00", "待处理", "", None,
    ]]
    assert update_payload == {"update_records": {
        "rec_keep": LarkCli._fields(update, {"A": "ou_a"}),
    }}
    assert not any("+record-upsert" in call for call in calls)


def test_apply_changes_keeps_create_and_update_batches_at_or_below_200():
    calls = []

    def runner(args, **kwargs):
        calls.append(args)
        return Result(0, '{"ok":true,"data":{}}')

    creates = [BaseRecord("", f"NEW-{index}", "", "A", NOW, NOW) for index in range(201)]
    updates = [BaseRecord(f"rec_{index}", f"KEEP-{index}", "", "A", NOW, NOW) for index in range(201)]

    LarkCli("lark-cli.cmd", runner=runner).apply_changes(
        FeishuResource("app", "table", "https://base"),
        ChangeSet(creates, updates, [], {}),
        {"A": "ou_a"},
    )

    create_sizes = [
        len(json.loads(call[call.index("--json") + 1])["rows"])
        for call in calls if "+record-batch-create" in call
    ]
    update_sizes = [
        len(json.loads(call[call.index("--json") + 1])["update_records"])
        for call in calls if "+record-batch-update" in call
    ]
    assert max(create_sizes) <= 200
    assert max(update_sizes) <= 200
    assert sum(create_sizes) == 201
    assert sum(update_sizes) == 201


def test_apply_changes_splits_batches_before_windows_command_limit():
    calls = []

    def runner(args, **kwargs):
        calls.append(args)
        return Result(0, '{"ok":true,"data":{}}')

    description = "x" * 500
    updates = [
        BaseRecord(f"rec_{index}", f"KEEP-{index}", description, "A", NOW, NOW)
        for index in range(236)
    ]

    LarkCli("lark-cli.cmd", runner=runner).apply_changes(
        FeishuResource("app", "table", "https://base"),
        ChangeSet([], updates, [], {}),
        {"A": "ou_a"},
    )

    update_calls = [call for call in calls if "+record-batch-update" in call]
    payloads = [call[call.index("--json") + 1] for call in update_calls]
    assert len(update_calls) > 2
    assert all(len(payload) <= 16_000 for payload in payloads)
    assert sum(len(json.loads(payload)["update_records"]) for payload in payloads) == 236


def test_apply_changes_stops_after_failed_batch_before_update_or_delete():
    calls = []

    def runner(args, **kwargs):
        calls.append(args)
        if "+record-batch-create" in args:
            raise LarkCliError("batch failed")
        return Result(0, '{"ok":true,"data":{}}')

    create = BaseRecord("", "NEW", "", "A", NOW, NOW)
    update = BaseRecord("rec_keep", "KEEP", "", "A", NOW, NOW)
    delete = BaseRecord("rec_drop", "DROP", "", "A", NOW, NOW)

    with pytest.raises(LarkCliError, match="batch failed"):
        LarkCli("lark-cli.cmd", runner=runner).apply_changes(
            FeishuResource("app", "table", "https://base"),
            ChangeSet([create], [update], [delete], {}),
            {"A": "ou_a"},
        )

    assert sum("+record-batch-create" in call for call in calls) == 1
    assert not any("+record-batch-update" in call or "+record-delete" in call for call in calls)


def test_apply_changes_rejects_unmapped_operator_before_any_write():
    calls = []
    def runner(args, **kwargs):
        calls.append(args)
        return Result(0, '{"ok":true,"data":{}}')
    lark = LarkCli("lark-cli.cmd", runner=runner)
    create = BaseRecord("", "NEW", "desc", "UNKNOWN", NOW, NOW)
    update = BaseRecord("rec_keep", "KEEP", "desc", "A", NOW, NOW)
    delete = BaseRecord("rec_drop", "DROP", "desc", "A", NOW, NOW)
    changes = ChangeSet([create], [update], [delete], {})

    with pytest.raises(LarkCliError, match=r"1 operator mapping\(s\) missing") as exc:
        lark.apply_changes(
            FeishuResource("app", "table", "https://base"), changes, {"A": "ou_a"}
        )

    assert calls == []
    assert "UNKNOWN" not in str(exc.value)
    assert "ou_a" not in str(exc.value)


@pytest.mark.parametrize("raw_status", [
    "待处理",
    {"name": "待处理"},
    [{"name": "待处理"}],
])
def test_list_records_normalizes_select_status(raw_status):
    class FakeLark(LarkCli):
        def __init__(self): pass
        def run(self, args, **kwargs):
            return {"records": [{
                "record_id": "rec_1",
                "fields": {
                    "系统订单号": "ORDER-1",
                    "处理状态": raw_status,
                    "可组合数量": "31/10",
                },
            }], "has_more": False}

    rows = FakeLark().list_records(FeishuResource("app", "table", "https://base"))

    assert rows[0].status == "待处理"
    assert rows[0].composable_quantity == 31
    assert rows[0].required_quantity == 10


@pytest.mark.parametrize("raw_quantity", [31, "31", [{"text": "31/10"}]])
def test_list_records_accepts_legacy_and_structured_composable_quantity(raw_quantity):
    class FakeLark(LarkCli):
        def __init__(self): pass
        def run(self, args, **kwargs):
            return {"records": [{
                "record_id": "rec_1",
                "fields": {"系统订单号": "ORDER-1", "可组合数量": raw_quantity},
            }], "has_more": False}

    row = FakeLark().list_records(FeishuResource("app", "table", "https://base"))[0]

    assert (row.composable_quantity, row.required_quantity) == (
        (31, 10) if isinstance(raw_quantity, list) else (31, 0)
    )


@pytest.mark.parametrize("raw_operator", [
    {"id": "ou_a", "name": "A"},
    [{"id": "ou_a", "name": "A"}],
])
def test_list_records_restores_user_field_name(raw_operator):
    class FakeLark(LarkCli):
        def __init__(self): pass
        def run(self, args, **kwargs):
            return {"records": [{
                "record_id": "rec_1",
                "fields": {
                    "系统订单号": "ORDER-1",
                    "运营": raw_operator,
                },
            }], "has_more": False}

    rows = FakeLark().list_records(FeishuResource("app", "table", "https://base"))

    assert rows[0].operator == "A"


def test_list_records_rejects_invalid_user_field_response():
    class FakeLark(LarkCli):
        def __init__(self): pass
        def run(self, args, **kwargs):
            return {"records": [{
                "record_id": "rec_1",
                "fields": {
                    "系统订单号": "ORDER-1",
                    "运营": {"id": "ou_a"},
                },
            }], "has_more": False}

    with pytest.raises(LarkCliError, match="invalid user field response"):
        FakeLark().list_records(FeishuResource("app", "table", "https://base"))


def test_list_records_restores_columnar_rows_and_paginates_by_row_count():
    class FakeLark(LarkCli):
        def __init__(self): self.offsets = []; self.calls = 0
        def run(self, args, **kwargs):
            offset = int(args[args.index("--offset") + 1]); self.offsets.append(offset)
            code = "A" if self.calls == 0 else "B"
            self.calls += 1
            return {
                "fields": ["系统订单号", "处理状态", "备注"],
                "data": [[code, "待处理", "note-" + code]],
                "record_id_list": ["rec_" + code.lower()],
                "has_more": self.calls == 1,
            }
    lark = FakeLark()

    rows = lark.list_records(FeishuResource("app", "table", "https://base"))

    assert lark.offsets == [0, 1]
    assert [(row.record_id, row.order_code, row.status, row.user_note) for row in rows] == [
        ("rec_a", "A", "待处理", "note-A"),
        ("rec_b", "B", "待处理", "note-B"),
    ]


@pytest.mark.parametrize("response", [
    {"fields": ["系统订单号"], "data": [["A"], ["B"]], "record_id_list": ["rec_a"]},
    {"fields": ["系统订单号", "处理状态"], "data": [["A"]], "record_id_list": ["rec_a"]},
])
def test_list_records_rejects_invalid_columnar_shape(response):
    class FakeLark(LarkCli):
        def __init__(self): pass
        def run(self, args, **kwargs): return {**response, "has_more": False}

    with pytest.raises(LarkCliError, match="invalid columnar record response"):
        FakeLark().list_records(FeishuResource("app", "table", "https://base"))


def order(code, operator="A"):
    return OrderDetail(code, "desc", operator, NOW, NOW, (OrderLine("S", 1),))


def record(code, status="待处理", note=""):
    return BaseRecord("rec_"+code, code, "old", "A", NOW, NOW, status, None, note)


def test_diff_preserves_user_fields_and_deletes_pending_only():
    changes = plan_base_changes({"NEW":order("NEW"), "KEEP":order("KEEP")},
        {"KEEP":record("KEEP", note="keep me"), "DROP":record("DROP"), "DONE":record("DONE","已处理")})
    assert [x.order_code for x in changes.create] == ["NEW"]
    assert changes.update[0].user_note == "keep me"
    assert [x.order_code for x in changes.delete] == ["DROP"]


def test_diff_skips_existing_record_when_saihe_fields_are_unchanged():
    current = BaseRecord(
        "rec_KEEP", "KEEP", "desc", "A", NOW, NOW,
        "已处理", NOW, "keep me",
    )

    changes = plan_base_changes({"KEEP": order("KEEP")}, {"KEEP": current})

    assert changes.update == []
    assert changes.update_fields == {}


def test_diff_reports_changed_saihe_fields_and_preserves_user_fields():
    current = BaseRecord(
        "rec_KEEP", "KEEP", "old description", "A", NOW, NOW,
        "已处理", NOW, "keep me",
    )

    changes = plan_base_changes({"KEEP": order("KEEP")}, {"KEEP": current})

    assert len(changes.update) == 1
    assert changes.update[0].status == "已处理"
    assert changes.update[0].handled_at == NOW
    assert changes.update[0].user_note == "keep me"
    assert changes.update_fields == {"KEEP": ("订单备注",)}


def test_diff_updates_changed_composable_quantity_and_preserves_user_fields():
    current = BaseRecord(
        "rec_KEEP", "KEEP", "desc", "A", NOW, NOW,
        "已处理", NOW, "keep me", 2,
    )
    target = OrderDetail(
        "KEEP", "desc", "A", NOW, NOW, (OrderLine("S", 1),), 5,
    )

    changes = plan_base_changes({"KEEP": target}, {"KEEP": current})

    assert changes.update[0].composable_quantity == 5
    assert changes.update[0].status == "已处理"
    assert changes.update[0].user_note == "keep me"
    assert changes.update_fields == {"KEEP": ("可组合数量",)}


def test_diff_updates_when_only_required_quantity_changes():
    current = BaseRecord(
        "rec_KEEP", "KEEP", "desc", "A", NOW, NOW,
        "已处理", NOW, "keep me", 5, 10,
    )
    target = OrderDetail(
        "KEEP", "desc", "A", NOW, NOW, (OrderLine("S", 1),), 5, 20,
    )

    changes = plan_base_changes({"KEEP": target}, {"KEEP": current})

    assert changes.update[0].required_quantity == 20
    assert changes.update_fields == {"KEEP": ("可组合数量",)}


def duplicate_record(record_id, code, status="待处理", note=""):
    return BaseRecord(record_id, code, "", "A", NOW, NOW, status, None, note)


def test_deduplicate_records_prefers_completed_then_note_then_first():
    plain = duplicate_record("rec_plain", "ORDER")
    noted = duplicate_record("rec_noted", "ORDER", note="keep context")
    completed = duplicate_record("rec_completed", "ORDER", status="已处理")

    result = deduplicate_records([plain, noted, completed])
    without_completed = deduplicate_records([plain, noted])
    equal_scores = deduplicate_records([plain, duplicate_record("rec_second", "ORDER")])

    assert result.existing["ORDER"].record_id == "rec_completed"
    assert [row.record_id for row in result.duplicates] == ["rec_plain", "rec_noted"]
    assert result.duplicate_order_codes == 1
    assert without_completed.existing["ORDER"].record_id == "rec_noted"
    assert equal_scores.existing["ORDER"].record_id == "rec_plain"


def test_deduplicate_records_ignores_empty_codes_and_merges_delete_ids():
    empty_rows = [duplicate_record("empty_1", ""), duplicate_record("empty_2", "")]
    kept = duplicate_record("rec_kept", "ORDER")
    extra = duplicate_record("rec_extra", "ORDER")

    result = deduplicate_records([*empty_rows, kept, extra])
    changes = plan_base_changes({}, result.existing, [kept, *result.duplicates])

    assert "" not in result.existing
    assert all(row.record_id not in {"empty_1", "empty_2"} for row in result.duplicates)
    assert [row.record_id for row in changes.delete] == ["rec_kept", "rec_extra"]


def test_reconcile_is_idempotent_after_duplicates_are_removed():
    records = [duplicate_record("rec_a", "A"), duplicate_record("rec_b", "B")]
    dedup = deduplicate_records(records)

    changes = plan_base_changes({"A": order("A"), "B": order("B")}, dedup.existing, dedup.duplicates)

    assert dedup.duplicate_order_codes == 0
    assert changes.create == []
    assert [row.record_id for row in changes.update] == ["rec_a", "rec_b"]
    assert changes.delete == []


def test_operator_notification_counts_unmapped_and_failure():
    class Sender:
        def send_private_card(self, open_id, card):
            if open_id == "ou_b": raise LarkCliError("fail")
    rows = [record("1"), BaseRecord("2","2","","B",NOW,NOW), BaseRecord("3","3","","C",NOW,NOW)]
    stats = notify_operators(
        rows, {"A":"ou_a","B":"ou_b"}, "https://base", Sender(),
        NotificationConfig("production", ()),
    )
    assert (stats.total_reminders, stats.operators_due, stats.attempted, stats.succeeded, stats.failed) == (3,3,2,1,1)
    assert stats.mode == "production"
    assert build_operator_card(2, "https://base")["schema"] == "2.0"


def test_logs_redacted_private_delivery_failure_and_continues(caplog):
    class Sender:
        def send_private_card(self, open_id, card):
            if open_id == "ou_sensitive1234":
                raise LarkCliError("request denied")

    rows = [record("1"), BaseRecord("2", "2", "", "B", NOW, NOW)]

    stats = notify_operators(
        rows,
        {"A": "ou_sensitive1234", "B": "ou_success5678"},
        "https://base",
        Sender(),
        NotificationConfig("production", ()),
    )

    assert (stats.attempted, stats.succeeded, stats.failed) == (2, 1, 1)
    assert "recipient=***1234" in caplog.text
    assert "request denied" in caplog.text
    assert "ou_sensitive1234" not in caplog.text


def test_disabled_notification_keeps_population_without_private_messages():
    class Sender:
        def __init__(self): self.calls = []
        def send_private_card(self, open_id, card): self.calls.append((open_id, card))
    sender = Sender()
    rows = [record("1"), record("2"), BaseRecord("3","3","","B",NOW,NOW)]

    stats = notify_operators(
        rows, {"A":"ou_a","B":"ou_b"}, "https://base", sender,
        NotificationConfig("disabled", ("ou_test",)),
    )

    assert sender.calls == []
    assert (stats.total_reminders, stats.operators_due, stats.attempted) == (3, 2, 0)
    assert stats.mode == "disabled"


def test_test_notification_sends_total_to_each_test_recipient():
    class Sender:
        def __init__(self): self.calls = []
        def send_private_card(self, open_id, card): self.calls.append((open_id, card))
    sender = Sender()
    rows = [record("1"), record("2"), BaseRecord("3","3","","B",NOW,NOW)]

    stats = notify_operators(
        rows, {"A":"ou_a","B":"ou_b"}, "https://base", sender,
        NotificationConfig("test", ("ou_test_1", "ou_test_2")),
    )

    assert [open_id for open_id, _ in sender.calls] == ["ou_test_1", "ou_test_2"]
    assert all("<font color='orange'>3</font>" in str(card) for _, card in sender.calls)
    assert (stats.total_reminders, stats.operators_due, stats.attempted, stats.succeeded, stats.failed) == (3,2,2,2,0)
    assert stats.mode == "test"


def test_operator_card_uses_yellow_alert_style():
    card = build_operator_card(3, "https://base")
    header = card["header"]
    elements = card["body"]["elements"]
    button = next(element for element in elements if element["tag"] == "button")
    text = str(card)

    assert header["template"] == "yellow"
    assert header["title"]["content"] == "待处理到货提醒"
    assert "icon" not in header
    assert "<font color='orange'>3</font>" in text
    assert "条到货提醒待处理" in text
    assert "请核对到货订单，并在多维表格中更新处理状态与备注。" in text
    assert button["text"]["content"] == "立即处理"
    assert button["type"] == "primary_filled"
    assert button["behaviors"][0]["default_url"] == "https://base"


def test_group_card_uses_inventory_warning_grid_style():
    from arrival_notification.models import NotificationStats

    card = build_group_card(NotificationStats(8, 3, 2, 2, 0, "test"), "https://base")
    inner = card["card"]
    header = inner["header"]
    elements = inner["body"]["elements"]
    grids = [element for element in elements if element["tag"] == "column_set"]
    button = next(element for element in elements if element["tag"] == "button")
    text = str(card)

    assert header["title"]["content"] == "到货提醒运行汇总"
    assert header["template"] == "blue"
    assert "icon" not in header
    assert [len(grid["columns"]) for grid in grids] == [3, 2]
    for label in ("到货提醒总数", "应通知运营", "实际尝试", "私聊成功", "私聊失败"):
        assert label in text
    assert "<font color='green'>2</font>" in text
    assert "<font color='red'>0</font>" in text
    assert "测试通知" in text
    assert button["text"]["content"] == "查看到货提醒明细"
    assert button["behaviors"][0]["default_url"] == "https://base"
