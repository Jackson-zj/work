import json
import logging
import traceback

import httpx
import pytest

from app.config import Settings


def test_base_token_http_error_reports_safe_response_context(tmp_path):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    transport = httpx.MockTransport(lambda request: httpx.Response(
        400,
        headers={"x-tt-logid": "trace_BASE-1"},
        json={"code": 48001, "msg": "鉴权错误 secret=hidden"},
    ))

    with pytest.raises(FeishuBaseError) as error:
        FeishuBaseClient(
            settings(tmp_path), transport=transport, sleep=lambda _: None
        )._get_tenant_token()

    text = str(error.value)
    assert "HTTP 400" in text
    assert "code=48001" in text
    assert "log_id=trace_BASE-1" in text
    assert "hidden" not in text
from app.inventory_sync import InventorySyncPlan, RemoteAlertRecord
from app.state_store import BaseMetadata


def settings(tmp_path):
    return Settings(
        "https://example.test", 1536, "id", "secret",
        "https://example.test/hook", "cli_test", "app-secret", "folder-token",
        sales_plan_file_path=tmp_path / "plan.xlsx",
        state_db_path=tmp_path / "state.db",
    )


def metadata():
    return BaseMetadata(
        "private-base-token", "tbl-one", "https://example.test/base"
    )


def token_response():
    return httpx.Response(200, json={
        "code": 0, "tenant_access_token": "token", "expire": 7200,
    })


def empty_record_page():
    return {
        "data": [],
        "fields": [],
        "field_id_list": [],
        "record_id_list": [],
        "has_more": False,
    }


def test_schema_uses_inventory_table_and_processing_field_types():
    from app.feishu_base import FIELD_SPECS, TABLE_NAME

    specs = dict(FIELD_SPECS)

    assert TABLE_NAME == "库存预警"
    assert FIELD_SPECS[0] == ("product", {"name": "商品", "type": "text"})
    assert specs["asin"] == {"name": "ASIN", "type": "text"}
    assert specs["operator"] == {
        "name": "运营", "type": "user", "multiple": False,
    }
    assert [key for key, _ in FIELD_SPECS] == [
        "product",
        "asin",
        "sku",
        "operator",
        "status",
        "current_target",
        "current_month_sales",
        "next_target",
        "following_target",
        "required",
        "available",
        "in_transit",
        "overseas",
        "support",
        "shortage",
        "estimated_stockout_date",
        "system_notice",
        "started_at",
        "completed_at",
        "remark",
    ]
    assert specs["current_month_sales"] == {
        "name": "当月销量",
        "type": "number",
        "style": {"type": "plain", "precision": 0},
    }
    assert specs["status"] == {
        "name": "处理状态",
        "type": "select",
        "multiple": False,
        "options": [
            {"name": "待处理"},
            {"name": "不补货"},
            {"name": "已采购"},
        ],
    }
    assert specs["following_target"]["name"] == "下下月计划"
    assert specs["required"]["name"] == "三月计划合计"
    assert specs["started_at"]["type"] == "datetime"
    assert specs["completed_at"]["type"] == "datetime"
    assert specs["in_transit"]["name"] == "在途数量"
    assert specs["estimated_stockout_date"] == {
        "name": "预计断货日期",
        "type": "datetime",
        "style": {"format": "yyyy-MM-dd"},
    }
    assert specs["system_notice"] == {
        "name": "系统提示",
        "type": "text",
    }
    assert specs["remark"] == {"name": "备注", "type": "text"}


def test_workflow_body_uses_requested_dataset_table_and_suffix():
    from app.feishu_base import completion_workflow_body

    body = completion_workflow_body(
        "token",
        table_name="库存预警-一部DE",
        workflow_suffix="一部DE",
    )

    assert body["title"] == "库存预警已采购时间记录-一部DE"
    watched = body["steps"][0]["data"]["field_watch_info"][0]
    assert watched["value"][0]["value"]["name"] == "已采购"
    assert (
        body["steps"][0]["data"]["table_name"]
        == "库存预警-一部DE"
    )
    assert (
        body["steps"][1]["data"]["table_name"]
        == "库存预警-一部DE"
    )


def test_record_listing_reads_all_offset_pages_and_maps_record_ids(tmp_path):
    from app.feishu_base import FeishuBaseClient

    offsets = []

    def handler(request):
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        offset = int(request.url.params["offset"])
        offsets.append(offset)
        return httpx.Response(200, json={"code": 0, "data": {
            "data": [[f"B{offset}", offset]],
            "fields": ["ASIN", "预计缺口"],
            "field_id_list": ["fld-asin", "fld-shortage"],
            "record_id_list": [f"rec-{offset}"],
            "has_more": offset == 0,
        }})

    records = FeishuBaseClient(
        settings(tmp_path), httpx.MockTransport(handler)
    ).list_inventory_records(metadata())

    assert offsets == [0, 200]
    assert records == [
        RemoteAlertRecord("rec-0", {"ASIN": "B0", "预计缺口": 0}),
        RemoteAlertRecord(
            "rec-200", {"ASIN": "B200", "预计缺口": 200}
        ),
    ]


def test_record_listing_rejects_misaligned_columnar_arrays(tmp_path):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    def handler(request):
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        return httpx.Response(200, json={"code": 0, "data": {
            "data": [["B1"]],
            "fields": ["ASIN"],
            "field_id_list": ["fld-asin"],
            "record_id_list": [],
            "has_more": False,
        }})

    with pytest.raises(
        FeishuBaseError, match="record listing response was invalid"
    ):
        FeishuBaseClient(
            settings(tmp_path), httpx.MockTransport(handler)
        ).list_inventory_records(metadata())


def test_workflow_bodies_record_terminal_states_and_clear_on_reopen():
    from app.feishu_base import (
        completion_workflow_body,
        ignored_workflow_body,
        reopen_workflow_body,
    )

    complete = completion_workflow_body("one")
    ignored = ignored_workflow_body("three")
    reopen = reopen_workflow_body("two")

    assert complete["steps"][0]["data"]["field_watch_info"][0]["value"] == [
        {"value_type": "option", "value": {"name": "已采购"}}
    ]
    assert complete["steps"][1]["data"]["field_values"][0]["value"] == [
        {"value_type": "ref", "value": "$.trigger_complete.startTime"}
    ]
    assert ignored["steps"][0]["data"]["field_watch_info"][0]["value"] == [
        {"value_type": "option", "value": {"name": "不补货"}}
    ]
    assert ignored["steps"][1]["data"]["field_values"][0]["value"] == [
        {"value_type": "ref", "value": "$.trigger_ignored.startTime"}
    ]
    assert reopen["steps"][0]["data"]["field_watch_info"][0]["value"] == [
        {"value_type": "option", "value": {"name": "待处理"}}
    ]
    assert reopen["steps"][1]["data"]["field_values"][0]["value"] == []


def test_sync_batches_create_and_update_before_delete(tmp_path):
    from app.feishu_base import FeishuBaseClient

    paths = []
    bodies = []

    def handler(request):
        paths.append(request.url.path)
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"code": 0, "data": {}})

    plan = InventorySyncPlan(
        tuple({"ASIN": f"C{i}"} for i in range(201)),
        tuple((f"rec-u-{i}", {"预计缺口": i}) for i in range(201)),
        tuple(f"rec-d-{i}" for i in range(201)),
    )
    FeishuBaseClient(
        settings(tmp_path), httpx.MockTransport(handler)
    ).apply_inventory_sync(metadata(), plan)

    business_paths = paths[1:]
    assert sum(path.endswith("/batch_create") for path in business_paths) == 2
    assert sum(path.endswith("/batch_update") for path in business_paths) == 2
    assert sum(path.endswith("/batch_delete") for path in business_paths) == 2
    first_delete = next(
        i for i, path in enumerate(business_paths)
        if path.endswith("/batch_delete")
    )
    assert all(
        path.endswith(("/batch_create", "/batch_update"))
        for path in business_paths[:first_delete]
    )
    assert bodies[0]["fields"] == ["ASIN"]
    assert bodies[0]["rows"][:2] == [["C0"], ["C1"]]
    assert bodies[2]["update_records"]["rec-u-0"] == {"预计缺口": 0}
    assert bodies[4]["record_id_list"][0] == "rec-d-0"


def test_update_failure_prevents_delete(tmp_path):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    paths = []

    def handler(request):
        paths.append(request.url.path)
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        code = 1254000 if request.url.path.endswith("/batch_update") else 0
        return httpx.Response(200, json={"code": code, "data": {}})

    plan = InventorySyncPlan(
        (), (("rec-u", {"预计缺口": 1}),), ("rec-d",),
    )
    with pytest.raises(FeishuBaseError):
        FeishuBaseClient(
            settings(tmp_path), httpx.MockTransport(handler)
        ).apply_inventory_sync(metadata(), plan)

    assert not any(path.endswith("/batch_delete") for path in paths)


def test_base_error_hides_credentials_tokens_and_response_body(tmp_path):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    def handler(request):
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        return httpx.Response(
            500, text="app-secret folder-token private-base-token private-data"
        )

    with pytest.raises(FeishuBaseError) as error:
        FeishuBaseClient(
            settings(tmp_path), httpx.MockTransport(handler)
        ).list_inventory_records(metadata())

    rendered = str(error.value) + "".join(
        traceback.format_exception(error.value)
    )
    for secret in (
        "app-secret", "folder-token", "private-base-token", "private-data",
    ):
        assert secret not in rendered


def field_items(current_name="当前月计划（2026-07）",
                next_name="下月计划（2026-08）"):
    from app.feishu_base import FIELD_SPECS

    items = []
    for key, original in FIELD_SPECS:
        value = json.loads(json.dumps(original, ensure_ascii=False))
        if key == "current_target":
            value["name"] = current_name
        elif key == "next_target":
            value["name"] = next_name
        items.append({"field_id": f"fld-{key}", **value})
    return items


def test_month_rollover_resets_records_before_renaming_fields(tmp_path):
    from app.feishu_base import FeishuBaseClient

    calls = []

    def handler(request):
        calls.append((
            request.method,
            request.url.path,
            json.loads(request.content) if request.content else None,
        ))
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        if request.url.path.endswith("/fields"):
            fields = field_items()
            return httpx.Response(200, json={"code": 0, "data": {
                "fields": fields,
                "total": len(fields),
            }})
        if request.url.path.endswith("/records"):
            return httpx.Response(200, json={"code": 0, "data": {
                "data": [["A1"], ["A2"]],
                "fields": ["ASIN"],
                "field_id_list": ["fld-asin"],
                "record_id_list": ["rec-1", "rec-2"],
                "has_more": False,
            }})
        return httpx.Response(200, json={"code": 0, "data": {}})

    FeishuBaseClient(
        settings(tmp_path), httpx.MockTransport(handler)
    )._validate_inventory_fields(
        "base-one", "tbl-one", "2026-08", "2026-09", {}
    )

    reset_index, reset = next(
        (index, body)
        for index, (method, path, body) in enumerate(calls)
        if method == "POST" and path.endswith("/records/batch_update")
    )
    first_month_rename = next(
        index
        for index, (method, path, _body) in enumerate(calls)
        if method == "PUT"
        and path.endswith((
            "/fields/fld-current_target",
            "/fields/fld-next_target",
        ))
    )
    assert reset == {
        "update_records": {
            "rec-1": {
                "处理状态": "待处理",
                "处理完成时间": None,
            },
            "rec-2": {
                "处理状态": "待处理",
                "处理完成时间": None,
            },
        }
    }
    assert reset_index < first_month_rename


def test_same_month_does_not_reset_processing_status(tmp_path):
    from app.feishu_base import FeishuBaseClient

    calls = []

    def handler(request):
        calls.append((request.method, request.url.path))
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        if request.url.path.endswith("/fields"):
            fields = field_items(
                "当前月计划（2026-08）",
                "下月计划（2026-09）",
            )
            return httpx.Response(200, json={"code": 0, "data": {
                "fields": fields,
                "total": len(fields),
            }})
        return httpx.Response(200, json={"code": 0, "data": {}})

    FeishuBaseClient(
        settings(tmp_path), httpx.MockTransport(handler)
    )._validate_inventory_fields(
        "base-one", "tbl-one", "2026-08", "2026-09", {}
    )

    assert not any(
        path.endswith("/records")
        or path.endswith("/records/batch_update")
        for _method, path in calls
    )


def test_invalid_managed_month_is_rejected_before_record_reset():
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    with pytest.raises(
        FeishuBaseError,
        match="field schema mismatch",
    ):
        FeishuBaseClient._is_month_rollover(
            [{"name": "当前月计划（2026-99）"}],
            "2026-08",
        )


def test_status_schema_accepts_same_options_in_feishu_display_order():
    from app.feishu_base import FIELD_SPECS, FeishuBaseClient

    spec = dict(FIELD_SPECS)["status"]
    field = {
        **spec,
        "options": [
            {"name": "待处理", "hue": "Purple"},
            {"name": "已采购", "hue": "Green"},
            {"name": "不补货", "hue": "Gray"},
        ],
    }

    FeishuBaseClient._assert_field_matches(None, field, spec)


def test_status_schema_still_rejects_extra_option():
    from app.feishu_base import FIELD_SPECS, FeishuBaseClient, FeishuBaseError

    spec = dict(FIELD_SPECS)["status"]
    field = {
        **spec,
        "options": [*spec["options"], {"name": "旧状态"}],
    }

    with pytest.raises(FeishuBaseError, match="处理状态"):
        FeishuBaseClient._assert_field_matches(None, field, spec)


def test_existing_table_creates_missing_following_month_field(tmp_path):
    from app.feishu_base import FeishuBaseClient

    calls = []
    fields = [
        field for field in field_items(
            "当前月计划（2026-08）", "下月计划（2026-09）"
        )
        if field["field_id"] != "fld-following_target"
    ]

    def handler(request):
        calls.append((request.method, request.url.path, request.content))
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        if request.url.path.endswith("/fields") and request.method == "GET":
            return httpx.Response(200, json={"code": 0, "data": {
                "fields": fields, "total": len(fields),
            }})
        if request.url.path.endswith("/fields") and request.method == "POST":
            body = json.loads(request.content)
            return httpx.Response(200, json={"code": 0, "data": {
                "field": {"field_id": "fld-following-created", **body},
            }})
        return httpx.Response(200, json={"code": 0, "data": {}})

    result = FeishuBaseClient(
        settings(tmp_path), httpx.MockTransport(handler)
    )._validate_inventory_fields(
        "base-one", "tbl-one", "2026-08", "2026-09", {}
    )

    assert result["following_target"] == "fld-following-created"
    creates = [
        json.loads(content) for method, path, content in calls
        if method == "POST" and path.endswith("/fields")
    ]
    assert creates == [{
        "name": "下下月计划（2026-10）",
        "type": "number",
        "style": {"type": "plain", "precision": 0},
    }]


def test_rollover_reset_paginates_and_batches_every_record(tmp_path):
    from app.feishu_base import FeishuBaseClient

    update_bodies = []

    def handler(request):
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        if request.url.path.endswith("/records"):
            offset = int(request.url.params["offset"])
            count = 200 if offset == 0 else 1
            record_ids = [
                f"rec-{offset + index}" for index in range(count)
            ]
            return httpx.Response(200, json={"code": 0, "data": {
                "data": [
                    ["已完成", "2026-07-15 09:00:00", "跟进中"]
                    for _record_id in record_ids
                ],
                "fields": ["处理状态", "开始预警时间", "备注"],
                "field_id_list": [
                    "fld-status", "fld-started_at", "fld-remark",
                ],
                "record_id_list": record_ids,
                "has_more": offset == 0,
            }})
        if request.url.path.endswith("/records/batch_update"):
            update_bodies.append(json.loads(request.content))
            return httpx.Response(200, json={"code": 0, "data": {}})
        raise AssertionError(request.url.path)

    FeishuBaseClient(
        settings(tmp_path), httpx.MockTransport(handler)
    )._reset_processing_status("base-one", "tbl-one")

    assert [len(body["update_records"]) for body in update_bodies] == [
        200, 1,
    ]
    updated = {
        record_id: fields
        for body in update_bodies
        for record_id, fields in body["update_records"].items()
    }
    assert set(updated) == {f"rec-{index}" for index in range(201)}
    assert set(map(json.dumps, updated.values())) == {
        json.dumps({
            "处理状态": "待处理",
            "处理完成时间": None,
        })
    }


def test_each_dataset_table_detects_rollover_independently(tmp_path):
    from app.feishu_base import FeishuBaseClient

    record_tables = []

    def handler(request):
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        if request.url.path.endswith("/fields"):
            fields = field_items()
            return httpx.Response(200, json={"code": 0, "data": {
                "fields": fields,
                "total": len(fields),
            }})
        if request.url.path.endswith("/records"):
            record_tables.append(request.url.path.split("/")[-2])
            return httpx.Response(200, json={
                "code": 0,
                "data": empty_record_page(),
            })
        return httpx.Response(200, json={"code": 0, "data": {}})

    client = FeishuBaseClient(
        settings(tmp_path), httpx.MockTransport(handler)
    )
    for table_id in ("tbl-department2", "tbl-de", "tbl-uk"):
        client._validate_inventory_fields(
            "base-one", table_id, "2026-08", "2026-09", {}
        )

    assert record_tables == [
        "tbl-department2",
        "tbl-de",
        "tbl-uk",
    ]


def test_failed_rollover_reset_prevents_month_field_rename(tmp_path):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    calls = []

    def handler(request):
        calls.append((request.method, request.url.path))
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        if request.url.path.endswith("/fields"):
            fields = field_items()
            return httpx.Response(200, json={"code": 0, "data": {
                "fields": fields,
                "total": len(fields),
            }})
        if request.url.path.endswith("/records"):
            return httpx.Response(200, json={"code": 0, "data": {
                "data": [["A1"]],
                "fields": ["ASIN"],
                "field_id_list": ["fld-asin"],
                "record_id_list": ["rec-1"],
                "has_more": False,
            }})
        if request.url.path.endswith("/records/batch_update"):
            return httpx.Response(200, json={
                "code": 1254000,
                "msg": "private failure detail",
            })
        return httpx.Response(200, json={"code": 0, "data": {}})

    with pytest.raises(FeishuBaseError):
        FeishuBaseClient(
            settings(tmp_path), httpx.MockTransport(handler)
        )._validate_inventory_fields(
            "base-one", "tbl-one", "2026-08", "2026-09", {}
        )

    assert not any(
        method == "PUT" and "/fields/" in path
        for method, path in calls
    )


def test_ensure_validates_schema_renames_month_fields_and_enables_workflows(
    tmp_path,
):
    from app.feishu_base import (
        COMPLETION_WORKFLOW,
        IGNORED_WORKFLOW,
        REOPEN_WORKFLOW,
        TABLE_NAME,
        FeishuBaseClient,
    )

    calls = []
    saved = BaseMetadata(
        "base-one",
        "tbl-one",
        "https://example.test/base",
        (
            ("current_target", "fld-current_target"),
            ("next_target", "fld-next_target"),
        ),
    )

    def handler(request):
        calls.append((request.method, request.url.path, request.content))
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        if request.url.path.endswith("/tables"):
            return httpx.Response(200, json={"code": 0, "data": {
                "tables": [{"table_id": "tbl-one", "name": TABLE_NAME}],
                "total": 1,
            }})
        if request.url.path.endswith("/fields"):
            if request.method == "POST":
                body = json.loads(request.content)
                field_id = (
                    "fld-current_month_sales"
                    if body["name"] == "当月销量"
                    else (
                        "fld-overseas"
                        if body["name"] == "海外库存"
                        else (
                            "fld-estimated_stockout_date"
                            if body["name"] == "预计断货日期"
                            else (
                                "fld-system_notice"
                                if body["name"] == "系统提示"
                                else "fld-remark"
                            )
                        )
                    )
                )
                return httpx.Response(200, json={"code": 0, "data": {
                    "field": {
                        "field_id": field_id,
                        **body,
                    },
                }})
            fields = [
                item for item in field_items()
                if item["field_id"] not in {
                    "fld-current_month_sales",
                    "fld-in_transit",
                    "fld-overseas",
                    "fld-estimated_stockout_date",
                    "fld-system_notice",
                    "fld-remark",
                }
            ]
            fields.extend([
                {
                    "field_id": "fld-delivering",
                    "name": "运输途中",
                    "type": "number",
                    "style": {"type": "plain", "precision": 0},
                },
                {
                    "field_id": "fld-purchasing",
                    "name": "采购中",
                    "type": "number",
                    "style": {"type": "plain", "precision": 0},
                },
            ])
            next(
                item for item in fields
                if item["field_id"] == "fld-status"
            )["options"] = [
                {
                    "name": "待处理",
                    "hue": "Blue",
                    "lightness": "Lighter",
                },
                {
                    "name": "已完成",
                    "hue": "Green",
                    "lightness": "Light",
                },
            ]
            return httpx.Response(200, json={"code": 0, "data": {
                "fields": fields, "total": len(fields),
            }})
        if request.url.path.endswith("/records"):
            return httpx.Response(200, json={
                "code": 0,
                "data": empty_record_page(),
            })
        if request.url.path.endswith("/views"):
            return httpx.Response(200, json={"code": 0, "data": {
                "views": [{"view_id": "vew-main", "type": "grid"}],
                "total": 1,
            }})
        if request.url.path.endswith("/visible_fields"):
            return httpx.Response(200, json={
                "code": 0, "data": {"visible_fields": []},
            })
        if request.url.path.endswith("/workflows/list"):
            return httpx.Response(200, json={"code": 0, "data": {
                "items": [],
            }})
        if request.url.path.endswith("/workflows"):
            title = json.loads(request.content)["title"]
            workflow_id = {
                COMPLETION_WORKFLOW: "wkf-complete",
                REOPEN_WORKFLOW: "wkf-reopen",
                IGNORED_WORKFLOW: "wkf-ignored",
            }[title]
            return httpx.Response(200, json={"code": 0, "data": {
                "workflow": {
                    "workflow_id": workflow_id,
                    "status": "disabled",
                },
            }})
        return httpx.Response(200, json={"code": 0, "data": {}})

    result = FeishuBaseClient(
        settings(tmp_path), httpx.MockTransport(handler)
    ).ensure_inventory_base(saved, "2026-08", "2026-09")

    assert result.table_id == "tbl-one"
    assert dict(result.field_ids)["operator"] == "fld-operator"
    assert (
        dict(result.field_ids)["current_month_sales"]
        == "fld-current_month_sales"
    )
    assert dict(result.workflow_ids) == {
        "complete": "wkf-complete",
        "reopen": "wkf-reopen",
        "ignored": "wkf-ignored",
    }
    field_updates = [
        json.loads(content) for method, path, content in calls
        if method == "PUT" and "/fields/" in path
    ]
    assert [body["name"] for body in field_updates] == [
        "处理状态",
        "当前月计划（2026-08）",
        "下月计划（2026-09）",
        "下下月计划（2026-10）",
        "在途数量",
    ]
    field_creates = [
        json.loads(content) for method, path, content in calls
        if method == "POST" and path.endswith("/fields")
    ]
    assert field_creates == [
        {
            "name": "当月销量",
            "type": "number",
            "style": {"type": "plain", "precision": 0},
        },
        {
            "name": "海外库存",
            "type": "number",
            "style": {"type": "plain", "precision": 0},
        },
        {
            "name": "预计断货日期",
            "type": "datetime",
            "style": {"format": "yyyy-MM-dd"},
        },
        {"name": "系统提示", "type": "text"},
        {"name": "备注", "type": "text"},
    ]
    visible_field_updates = [
        json.loads(content) for method, path, content in calls
        if method == "PUT" and path.endswith("/visible_fields")
    ]
    assert visible_field_updates == [{
        "visible_fields": [
            "商品",
            "ASIN",
            "自定义 SKU",
            "运营",
            "处理状态",
            "当前月计划（2026-08）",
            "当月销量",
            "下月计划（2026-09）",
            "下下月计划（2026-10）",
            "三月计划合计",
            "可用库存",
            "在途数量",
            "海外库存",
            "可支撑库存",
            "预计缺口",
            "预计断货日期",
            "系统提示",
            "开始预警时间",
            "处理完成时间",
            "备注",
        ],
    }]
    enabled = [
        path for method, path, _ in calls
        if method == "PATCH" and path.endswith("/enable")
    ]
    assert len(enabled) == 3
    assert not any(
        method == "POST" and path.endswith("/tables")
        for method, path, _ in calls
    )
    assert not any(method == "DELETE" for method, _, _ in calls)


def test_duplicate_managed_bases_abort_before_creation(tmp_path):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    paths = []

    def handler(request):
        paths.append(request.url.path)
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        return httpx.Response(200, json={"code": 0, "data": {
            "files": [
                {
                    "name": "库存预警汇总（多维表格）",
                    "type": "bitable",
                    "token": "one",
                    "url": "https://example.test/one",
                },
                {
                    "name": "库存预警汇总（多维表格）",
                    "type": "bitable",
                    "token": "two",
                    "url": "https://example.test/two",
                },
            ],
            "has_more": False,
        }})

    with pytest.raises(FeishuBaseError, match="Multiple managed"):
        FeishuBaseClient(
            settings(tmp_path), httpx.MockTransport(handler)
        ).ensure_inventory_base(None, "2026-08", "2026-09")

    assert not any(path.endswith("/base/v3/bases") for path in paths)


def test_department2_table_migrates_legacy_name(tmp_path):
    from app.feishu_base import FeishuBaseClient

    calls = []

    def handler(request):
        calls.append((
            request.method,
            request.url.path,
            request.content,
        ))
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        if (
            request.method == "GET"
            and request.url.path.endswith("/tables")
        ):
            return httpx.Response(200, json={"code": 0, "data": {
                "tables": [{
                    "table_id": "tbl-legacy",
                    "name": "库存预警",
                }],
                "total": 1,
            }})
        if (
            request.method == "PATCH"
            and request.url.path.endswith("/tables/tbl-legacy")
        ):
            return httpx.Response(200, json={"code": 0, "data": {}})
        raise AssertionError(request.url.path)

    client = FeishuBaseClient(
        settings(tmp_path), httpx.MockTransport(handler)
    )

    table_id = client._ensure_inventory_table(
        "base-token",
        "2026-08",
        "2026-09",
        "库存预警-二部",
    )

    assert table_id == "tbl-legacy"
    patch = next(call for call in calls if call[0] == "PATCH")
    assert json.loads(patch[2]) == {"name": "库存预警-二部"}
    assert not any(
        method == "POST" and path.endswith("/tables")
        for method, path, _ in calls
    )


def test_schema_mismatch_aborts_before_workflow_changes(tmp_path):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    paths = []
    fields = field_items(
        "当前月计划（2026-08）", "下月计划（2026-09）"
    )
    next(item for item in fields if item["name"] == "处理状态")[
        "options"
    ] = [{"name": "待处理"}]

    def handler(request):
        paths.append(request.url.path)
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        if request.url.path.endswith("/tables"):
            return httpx.Response(200, json={"code": 0, "data": {
                "tables": [{"table_id": "tbl-one", "name": "库存预警"}],
                "total": 1,
            }})
        if request.url.path.endswith("/fields"):
            return httpx.Response(200, json={"code": 0, "data": {
                "fields": fields, "total": len(fields),
            }})
        raise AssertionError("workflow endpoint must not be called")

    with pytest.raises(FeishuBaseError, match="处理状态"):
        FeishuBaseClient(
            settings(tmp_path), httpx.MockTransport(handler)
        ).ensure_inventory_base(metadata(), "2026-08", "2026-09")

    assert not any("/workflows" in path for path in paths)


def test_duplicate_field_name_aborts_even_when_saved_field_id_exists(tmp_path):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    fields = field_items(
        "当前月计划（2026-08）", "下月计划（2026-09）"
    )
    fields.append({
        **next(item for item in fields if item["name"] == "ASIN"),
        "field_id": "fld-asin-duplicate",
    })
    saved = BaseMetadata(
        "private-base-token",
        "tbl-one",
        "https://example.test/base",
        (("asin", "fld-asin"),),
    )

    def handler(request):
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        if request.url.path.endswith("/tables"):
            return httpx.Response(200, json={"code": 0, "data": {
                "tables": [{"table_id": "tbl-one", "name": "库存预警"}],
                "total": 1,
            }})
        if request.url.path.endswith("/fields"):
            return httpx.Response(200, json={"code": 0, "data": {
                "fields": fields, "total": len(fields),
            }})
        raise AssertionError("workflow endpoint must not be called")

    with pytest.raises(FeishuBaseError, match="Multiple.*ASIN"):
        FeishuBaseClient(
            settings(tmp_path), httpx.MockTransport(handler)
        ).ensure_inventory_base(saved, "2026-08", "2026-09")


def test_permanent_business_error_reports_safe_context_without_retry(
    tmp_path,
):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    attempts = 0

    def handler(request):
        nonlocal attempts
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        attempts += 1
        return httpx.Response(
            200,
            headers={"x-tt-logid": "log-permanent"},
            json={
                "code": 800004006,
                "msg": "param limit must be between 1 and 200",
            },
        )

    with pytest.raises(
        FeishuBaseError,
        match=(
            r"operation=records\.list code=800004006 "
            r"log_id=log-permanent"
        ),
    ):
        FeishuBaseClient(
            settings(tmp_path),
            httpx.MockTransport(handler),
            sleep=lambda _: None,
        ).list_inventory_records(metadata())

    assert attempts == 1


def test_invalid_json_is_not_retried(tmp_path):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    attempts = 0

    def handler(request):
        nonlocal attempts
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        attempts += 1
        return httpx.Response(
            200,
            headers={"x-tt-logid": "log-json"},
            text="not-json",
        )

    with pytest.raises(
        FeishuBaseError,
        match=r"operation=records\.list invalid_response log_id=log-json",
    ):
        FeishuBaseClient(
            settings(tmp_path),
            httpx.MockTransport(handler),
            sleep=lambda _: None,
        ).list_inventory_records(metadata())

    assert attempts == 1


def test_transient_business_error_retries_twice_then_succeeds(tmp_path):
    from app.feishu_base import FeishuBaseClient

    attempts = 0
    sleeps = []

    def handler(request):
        nonlocal attempts
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        attempts += 1
        if attempts < 3:
            return httpx.Response(
                200,
                headers={"x-tt-logid": f"log-{attempts}"},
                json={
                    "code": 99991400,
                    "msg": "request trigger frequency limit",
                },
            )
        return httpx.Response(
            200, json={"code": 0, "data": empty_record_page()}
        )

    records = FeishuBaseClient(
        settings(tmp_path),
        httpx.MockTransport(handler),
        sleep=sleeps.append,
    ).list_inventory_records(metadata())

    assert records == []
    assert attempts == 3
    assert sleeps == [1.0, 2.0]


def test_transient_business_error_reports_exhaustion(tmp_path):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    attempts = 0
    sleeps = []

    def handler(request):
        nonlocal attempts
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        attempts += 1
        return httpx.Response(
            200,
            headers={"x-tt-logid": f"log-{attempts}"},
            json={
                "code": 99991400,
                "msg": "request trigger frequency limit",
            },
        )

    with pytest.raises(
        FeishuBaseError,
        match=(
            r"operation=records\.list code=99991400 "
            r"log_id=log-3 retries_exhausted"
        ),
    ):
        FeishuBaseClient(
            settings(tmp_path),
            httpx.MockTransport(handler),
            sleep=sleeps.append,
        ).list_inventory_records(metadata())

    assert attempts == 3
    assert sleeps == [1.0, 2.0]


def test_field_update_rate_limit_retries_then_succeeds(tmp_path):
    from app.feishu_base import FeishuBaseClient

    attempts = 0
    sleeps = []

    def handler(request):
        nonlocal attempts
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        attempts += 1
        if attempts == 1:
            return httpx.Response(
                200,
                headers={"x-tt-logid": "log-limited"},
                json={
                    "code": 800004135,
                    "msg": "the method: OpenAPIUpdateField limited",
                },
            )
        return httpx.Response(200, json={"code": 0, "data": {}})

    result = FeishuBaseClient(
        settings(tmp_path),
        httpx.MockTransport(handler),
        sleep=sleeps.append,
    )._request(
        "PUT",
        "/base/v3/bases/base-one/tables/tbl-one/fields/fld-one",
        json={"name": "下月计划（2026-09）", "type": "number"},
    )

    assert result == {"code": 0, "data": {}}
    assert attempts == 2
    assert sleeps == [1.0]


def test_field_update_rate_limit_reports_exhaustion(tmp_path):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    attempts = 0
    sleeps = []

    def handler(request):
        nonlocal attempts
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        attempts += 1
        return httpx.Response(
            200,
            headers={"x-tt-logid": f"log-limited-{attempts}"},
            json={
                "code": 800004135,
                "msg": "the method: OpenAPIUpdateField limited",
            },
        )

    with pytest.raises(
        FeishuBaseError,
        match=(
            r"operation=fields\.update code=800004135 "
            r"log_id=log-limited-3 retries_exhausted"
        ),
    ):
        FeishuBaseClient(
            settings(tmp_path),
            httpx.MockTransport(handler),
            sleep=sleeps.append,
        )._request(
            "PUT",
            "/base/v3/bases/base-one/tables/tbl-one/fields/fld-one",
            json={"name": "下月计划（2026-09）", "type": "number"},
        )

    assert attempts == 3
    assert sleeps == [1.0, 2.0]


@pytest.mark.parametrize("status", [429, 500, 503])
def test_transient_http_status_retries(status, tmp_path):
    from app.feishu_base import FeishuBaseClient

    attempts = 0
    sleeps = []

    def handler(request):
        nonlocal attempts
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        attempts += 1
        if attempts == 1:
            return httpx.Response(
                status, headers={"x-tt-logid": "log-http"}
            )
        return httpx.Response(
            200, json={"code": 0, "data": empty_record_page()}
        )

    FeishuBaseClient(
        settings(tmp_path),
        httpx.MockTransport(handler),
        sleep=sleeps.append,
    ).list_inventory_records(metadata())

    assert attempts == 2
    assert sleeps == [1.0]


def test_http_400_is_not_retried(tmp_path):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    attempts = 0

    def handler(request):
        nonlocal attempts
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        attempts += 1
        return httpx.Response(
            400, headers={"x-tt-logid": "log-400"}
        )

    with pytest.raises(
        FeishuBaseError,
        match=(
            r"operation=records\.list http_status=400 "
            r"log_id=log-400"
        ),
    ):
        FeishuBaseClient(
            settings(tmp_path),
            httpx.MockTransport(handler),
            sleep=lambda _: None,
        ).list_inventory_records(metadata())

    assert attempts == 1


def test_transient_network_error_retries(tmp_path):
    from app.feishu_base import FeishuBaseClient

    attempts = 0
    sleeps = []

    def handler(request):
        nonlocal attempts
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        attempts += 1
        if attempts == 1:
            raise httpx.ConnectError("temporary", request=request)
        return httpx.Response(
            200, json={"code": 0, "data": empty_record_page()}
        )

    FeishuBaseClient(
        settings(tmp_path),
        httpx.MockTransport(handler),
        sleep=sleeps.append,
    ).list_inventory_records(metadata())

    assert attempts == 2
    assert sleeps == [1.0]


def test_retry_logs_redact_credentials_resources_and_body_values(
    tmp_path, caplog,
):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    plan = InventorySyncPlan(
        (),
        (("private-record-id", {"备注": "private-data"}),),
        (),
    )

    def handler(request):
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        return httpx.Response(
            200,
            headers={"x-tt-logid": "safe-log-id"},
            json={
                "code": 99991400,
                "msg": (
                    "request trigger frequency limit: "
                    "id app-secret folder-token private-base-token "
                    "tbl-one private-record-id private-data"
                ),
            },
        )

    caplog.set_level(logging.WARNING, logger="inventory_alert.feishu_base")
    with pytest.raises(FeishuBaseError) as error:
        FeishuBaseClient(
            settings(tmp_path),
            httpx.MockTransport(handler),
            sleep=lambda _: None,
        ).apply_inventory_sync(metadata(), plan)

    rendered = str(error.value) + caplog.text
    assert "operation=records.batch_update" in rendered
    assert "code=99991400" in rendered
    assert "safe-log-id" in rendered
    assert "request trigger frequency limit" in rendered
    for secret in (
        "app-secret",
        "folder-token",
        "private-base-token",
        "tbl-one",
        "private-record-id",
        "private-data",
    ):
        assert secret not in rendered


def test_non_idempotent_create_does_not_retry_http_500(tmp_path):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    attempts = 0
    sleeps = []

    def handler(request):
        nonlocal attempts
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        attempts += 1
        return httpx.Response(
            500, headers={"x-tt-logid": "log-create-500"}
        )

    plan = InventorySyncPlan(({"ASIN": "B001"},), (), ())
    with pytest.raises(FeishuBaseError):
        FeishuBaseClient(
            settings(tmp_path),
            httpx.MockTransport(handler),
            sleep=sleeps.append,
        ).apply_inventory_sync(metadata(), plan)

    assert attempts == 1
    assert sleeps == []


def test_non_idempotent_create_does_not_retry_ambiguous_timeout(tmp_path):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    attempts = 0
    sleeps = []

    def handler(request):
        nonlocal attempts
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        attempts += 1
        raise httpx.ReadTimeout("ambiguous", request=request)

    plan = InventorySyncPlan(({"ASIN": "B001"},), (), ())
    with pytest.raises(FeishuBaseError):
        FeishuBaseClient(
            settings(tmp_path),
            httpx.MockTransport(handler),
            sleep=sleeps.append,
        ).apply_inventory_sync(metadata(), plan)

    assert attempts == 1
    assert sleeps == []


def test_permanent_error_log_never_echoes_untrusted_message(
    tmp_path, caplog,
):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    def handler(request):
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        return httpx.Response(
            200,
            headers={"x-tt-logid": "safe-permanent-log-id"},
            json={
                "code": 800004006,
                "msg": "foreign-resource-xyz short-value 7 true",
            },
        )

    caplog.set_level(logging.ERROR, logger="inventory_alert.feishu_base")
    with pytest.raises(FeishuBaseError):
        FeishuBaseClient(
            settings(tmp_path),
            httpx.MockTransport(handler),
            sleep=lambda _: None,
        ).list_inventory_records(metadata())

    assert "safe-permanent-log-id" in caplog.text
    assert "[REDACTED]" in caplog.text
    for value in (
        "foreign-resource-xyz",
        "short-value",
        " 7 ",
        "true",
    ):
        assert value not in caplog.text
