from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
import logging
import re
import time
from uuid import uuid4

import httpx

from app.config import Settings
from app.http_retry import (
    RetryExhausted,
    RetryPolicy,
    execute_with_retry,
    safe_http_error_context,
    safe_http_response_context,
)
from app.inventory_sync import (
    InventorySyncPlan,
    RemoteAlertRecord,
    to_jsonable,
)
from app.state_store import BaseMetadata


LOGGER = logging.getLogger("inventory_alert.feishu_base")
BASE_TITLE = "库存预警汇总（多维表格）"
TABLE_NAME = "库存预警"
DATASET_TABLE_NAMES = {
    "department2_us": "库存预警-二部",
    "department1_de": "库存预警-一部DE",
    "department1_uk": "库存预警-一部UK",
}
COMPLETION_WORKFLOW = "库存预警已采购时间记录"
REOPEN_WORKFLOW = "库存预警完成状态撤回"
IGNORED_WORKFLOW = "库存预警不补货时间记录"
MAX_BATCH = 200
MAX_ATTEMPTS = 3
RETRY_DELAYS = (1.0, 2.0)
TRANSIENT_FEISHU_CODES = frozenset({99991400, 800004135})
NON_IDEMPOTENT_OPERATIONS = frozenset({
    "bases.create",
    "tables.create",
    "fields.create",
    "records.batch_create",
})
SAFE_FEISHU_MESSAGES = {
    99991400: "request trigger frequency limit",
}
MAX_LOG_MESSAGE = 300

FIELD_SPECS = (
    ("product", {"name": "商品", "type": "text"}),
    ("asin", {"name": "ASIN", "type": "text"}),
    ("sku", {"name": "自定义 SKU", "type": "text"}),
    ("operator", {"name": "运营", "type": "user", "multiple": False}),
    ("status", {
        "name": "处理状态",
        "type": "select",
        "multiple": False,
        "options": [
            {"name": "待处理"},
            {"name": "不补货"},
            {"name": "已采购"},
        ],
    }),
    ("current_target", {
        "name": "当前月计划",
        "type": "number",
        "style": {"type": "plain", "precision": 0},
    }),
    ("current_month_sales", {
        "name": "当月销量",
        "type": "number",
        "style": {"type": "plain", "precision": 0},
    }),
    ("next_target", {
        "name": "下月计划",
        "type": "number",
        "style": {"type": "plain", "precision": 0},
    }),
    ("following_target", {
        "name": "下下月计划",
        "type": "number",
        "style": {"type": "plain", "precision": 0},
    }),
    ("required", {
        "name": "三月计划合计",
        "type": "number",
        "style": {"type": "plain", "precision": 0},
    }),
    ("available", {
        "name": "可用库存",
        "type": "number",
        "style": {"type": "plain", "precision": 0},
    }),
    ("in_transit", {
        "name": "在途数量",
        "type": "number",
        "style": {"type": "plain", "precision": 0},
    }),
    ("overseas", {
        "name": "海外库存",
        "type": "number",
        "style": {"type": "plain", "precision": 0},
    }),
    ("support", {
        "name": "可支撑库存",
        "type": "number",
        "style": {"type": "plain", "precision": 0},
    }),
    ("shortage", {
        "name": "预计缺口",
        "type": "number",
        "style": {"type": "plain", "precision": 0},
    }),
    ("estimated_stockout_date", {
        "name": "预计断货日期",
        "type": "datetime",
        "style": {"format": "yyyy-MM-dd"},
    }),
    ("system_notice", {
        "name": "系统提示",
        "type": "text",
    }),
    ("started_at", {
        "name": "开始预警时间",
        "type": "datetime",
        "style": {"format": "yyyy-MM-dd HH:mm"},
    }),
    ("completed_at", {
        "name": "处理完成时间",
        "type": "datetime",
        "style": {"format": "yyyy-MM-dd HH:mm"},
    }),
    ("remark", {"name": "备注", "type": "text"}),
)


class FeishuBaseError(RuntimeError):
    pass


def completion_workflow_body(
    client_token: str,
    table_name: str = TABLE_NAME,
    workflow_suffix: str = "",
) -> dict:
    suffix = f"-{workflow_suffix}" if workflow_suffix else ""
    return {
        "client_token": client_token,
        "title": f"{COMPLETION_WORKFLOW}{suffix}",
        "steps": [
            {
                "id": "trigger_complete",
                "type": "SetRecordTrigger",
                "title": "处理状态变为已采购",
                "next": "set_completed_at",
                "data": {
                    "table_name": table_name,
                    "field_watch_info": [{
                        "field_name": "处理状态",
                        "operator": "is",
                        "value": [{
                            "value_type": "option",
                            "value": {"name": "已采购"},
                        }],
                    }],
                    "trigger_control_list": [],
                    "condition_list": None,
                },
            },
            {
                "id": "set_completed_at",
                "type": "SetRecordAction",
                "title": "记录处理完成时间",
                "next": None,
                "data": {
                    "table_name": table_name,
                    "ref_info": {"step_id": "trigger_complete"},
                    "field_values": [{
                        "field_name": "处理完成时间",
                        "value": [{
                            "value_type": "ref",
                            "value": "$.trigger_complete.startTime",
                        }],
                    }],
                },
            },
        ],
    }


def reopen_workflow_body(
    client_token: str,
    table_name: str = TABLE_NAME,
    workflow_suffix: str = "",
) -> dict:
    body = deepcopy(completion_workflow_body(
        client_token, table_name, workflow_suffix
    ))
    suffix = f"-{workflow_suffix}" if workflow_suffix else ""
    body["title"] = f"{REOPEN_WORKFLOW}{suffix}"
    body["steps"][0]["id"] = "trigger_reopen"
    body["steps"][0]["title"] = "处理状态变为待处理"
    body["steps"][0]["next"] = "clear_completed_at"
    watched = body["steps"][0]["data"]["field_watch_info"][0]
    watched["value"][0]["value"]["name"] = "待处理"
    body["steps"][1]["id"] = "clear_completed_at"
    body["steps"][1]["title"] = "清空处理完成时间"
    body["steps"][1]["data"]["ref_info"] = {"step_id": "trigger_reopen"}
    body["steps"][1]["data"]["field_values"][0]["value"] = []
    return body


def ignored_workflow_body(
    client_token: str,
    table_name: str = TABLE_NAME,
    workflow_suffix: str = "",
) -> dict:
    body = deepcopy(completion_workflow_body(
        client_token, table_name, workflow_suffix
    ))
    suffix = f"-{workflow_suffix}" if workflow_suffix else ""
    body["title"] = f"{IGNORED_WORKFLOW}{suffix}"
    body["steps"][0]["id"] = "trigger_ignored"
    body["steps"][0]["title"] = "处理状态变为不补货"
    watched = body["steps"][0]["data"]["field_watch_info"][0]
    watched["value"][0]["value"]["name"] = "不补货"
    body["steps"][1]["data"]["ref_info"] = {"step_id": "trigger_ignored"}
    body["steps"][1]["data"]["field_values"][0]["value"][0]["value"] = (
        "$.trigger_ignored.startTime"
    )
    return body


def _operation_name(method: str, path: str) -> str:
    if path.endswith("/records/batch_create"):
        return "records.batch_create"
    if path.endswith("/records/batch_update"):
        return "records.batch_update"
    if path.endswith("/records/batch_delete"):
        return "records.batch_delete"
    if path.endswith("/records"):
        return "records.list"
    if path.endswith("/workflows/list"):
        return "workflows.list"
    if path.endswith("/enable"):
        return "workflows.enable"
    if path.endswith("/workflows"):
        return "workflows.create"
    if path.endswith("/visible_fields"):
        return "views.visible_fields.update"
    if path.endswith("/views"):
        return "views.list"
    if "/fields/" in path:
        return "fields.update"
    if path.endswith("/fields"):
        return "fields.list" if method == "GET" else "fields.create"
    if path.endswith("/tables"):
        return "tables.list" if method == "GET" else "tables.create"
    if path.endswith("/base/v3/bases"):
        return "bases.create"
    if path.endswith("/drive/v1/files"):
        return "drive.files.list"
    return "base.request"


def _log_id(response: httpx.Response, payload: object = None) -> str:
    header_value = response.headers.get("x-tt-logid", "").strip()
    if header_value:
        return header_value
    if isinstance(payload, Mapping):
        error = payload.get("error")
        if isinstance(error, Mapping):
            value = error.get("log_id")
            if value:
                return str(value)
    return ""


def _is_transient_http_status(status: int) -> bool:
    return status == 429 or 500 <= status <= 599


class FeishuBaseClient:
    _BASE_URL = "https://open.feishu.cn/open-apis"

    def __init__(
        self,
        settings: Settings,
        transport: httpx.BaseTransport | None = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._app_id = settings.feishu_app_id
        self._app_secret = settings.feishu_app_secret
        self._folder_token = settings.feishu_folder_token
        self._client = httpx.Client(transport=transport, timeout=15)
        self._sleep = sleep
        self._tenant_token: str | None = None
        self._tenant_token_expires_at = 0.0

    def ensure_inventory_base(
        self,
        metadata: BaseMetadata | None,
        current_month: str,
        next_month: str,
        table_name: str = TABLE_NAME,
        workflow_suffix: str = "",
    ) -> BaseMetadata:
        if not current_month or not next_month:
            raise ValueError("current and next month are required")
        if metadata is None:
            metadata = self._discover_or_create_base()
        table_id = self._ensure_inventory_table(
            metadata.base_token,
            current_month,
            next_month,
            table_name,
        )
        field_ids = self._validate_inventory_fields(
            metadata.base_token,
            table_id,
            current_month,
            next_month,
            dict(metadata.field_ids) if metadata.table_id == table_id else {},
        )
        self._ensure_inventory_view_order(
            metadata.base_token,
            table_id,
            current_month,
            next_month,
        )
        workflow_ids = self._ensure_workflows(
            metadata.base_token,
            table_name,
            workflow_suffix,
        )
        return BaseMetadata(
            metadata.base_token,
            table_id,
            metadata.url,
            tuple(field_ids.items()),
            tuple(workflow_ids.items()),
        )

    def list_inventory_records(
        self, metadata: BaseMetadata
    ) -> list[RemoteAlertRecord]:
        records: list[RemoteAlertRecord] = []
        offset = 0
        while True:
            payload = self._request(
                "GET",
                self._table_path(metadata, "records"),
                params={"limit": MAX_BATCH, "offset": offset},
            )
            data = self._data(payload, "Feishu record listing response was invalid")
            records.extend(self._decode_record_page(data))
            if not data.get("has_more"):
                return records
            offset += MAX_BATCH

    def apply_inventory_sync(
        self, metadata: BaseMetadata, plan: InventorySyncPlan
    ) -> None:
        records_path = self._table_path(metadata, "records")
        creates = list(plan.creates)
        updates = list(plan.updates)
        deletes = list(plan.delete_record_ids)
        for offset in range(0, len(creates), MAX_BATCH):
            chunk = creates[offset:offset + MAX_BATCH]
            field_names = list(dict.fromkeys(
                name for fields in chunk for name in fields
            ))
            self._request(
                "POST",
                f"{records_path}/batch_create",
                json={
                    "fields": field_names,
                    "rows": [[
                        to_jsonable(fields.get(name))
                        for name in field_names
                    ] for fields in chunk],
                },
            )
        for offset in range(0, len(updates), MAX_BATCH):
            chunk = updates[offset:offset + MAX_BATCH]
            self._request(
                "POST",
                f"{records_path}/batch_update",
                json={"update_records": {
                    record_id: to_jsonable(fields)
                    for record_id, fields in chunk
                }},
            )
        for offset in range(0, len(deletes), MAX_BATCH):
            self._request(
                "POST",
                f"{records_path}/batch_delete",
                json={
                    "record_id_list": deletes[offset:offset + MAX_BATCH]
                },
            )

    def _discover_or_create_base(self) -> BaseMetadata:
        matches: list[BaseMetadata] = []
        page_token: str | None = None
        while True:
            params: dict[str, object] = {
                "folder_token": self._folder_token,
                "page_size": 200,
            }
            if page_token:
                params["page_token"] = page_token
            payload = self._request("GET", "/drive/v1/files", params=params)
            data = self._data(
                payload, "Feishu folder listing response was invalid"
            )
            files = data.get("files", data.get("items", []))
            if not isinstance(files, list):
                raise FeishuBaseError(
                    "Feishu folder listing response was invalid"
                )
            for item in files:
                if (
                    item.get("name") == BASE_TITLE
                    and item.get("type") == "bitable"
                ):
                    try:
                        matches.append(BaseMetadata(
                            str(item["token"]),
                            "",
                            str(item["url"]),
                        ))
                    except (KeyError, TypeError):
                        raise FeishuBaseError(
                            "Feishu folder listing response was invalid"
                        ) from None
            has_more = bool(data.get("has_more", False))
            if not has_more:
                break
            try:
                page_token = str(
                    data.get("next_page_token") or data["page_token"]
                )
            except (KeyError, TypeError):
                raise FeishuBaseError(
                    "Feishu folder listing response was invalid"
                ) from None
        if len(matches) > 1:
            raise FeishuBaseError("Multiple managed inventory Bases were found")
        if matches:
            return matches[0]

        payload = self._request(
            "POST",
            "/base/v3/bases",
            json={"name": BASE_TITLE, "folder_token": self._folder_token},
        )
        data = self._data(payload, "Feishu create Base response was invalid")
        base = data.get("base", data)
        try:
            base_token = str(
                base.get("base_token") or base.get("app_token") or base["token"]
            )
            url = str(base["url"])
        except (KeyError, TypeError, AttributeError):
            raise FeishuBaseError(
                "Feishu create Base response was invalid"
            ) from None
        return BaseMetadata(base_token, "", url)

    def _ensure_inventory_table(
        self,
        base_token: str,
        current_month: str,
        next_month: str,
        table_name: str = TABLE_NAME,
    ) -> str:
        path = f"/base/v3/bases/{base_token}/tables"
        tables = self._offset_items(
            path,
            limit=100,
            invalid_message="Feishu table listing response was invalid",
            collection_key="tables",
        )
        matches = [
            item for item in tables if item.get("name") == table_name
        ]
        if len(matches) > 1:
            raise FeishuBaseError(
                "Multiple inventory tables named 库存预警 were found"
            )
        if matches:
            try:
                return str(matches[0].get("table_id") or matches[0]["id"])
            except (KeyError, TypeError):
                raise FeishuBaseError(
                    "Feishu table listing response was invalid"
                ) from None
        if table_name == DATASET_TABLE_NAMES["department2_us"]:
            legacy = [
                item
                for item in tables
                if item.get("name") == TABLE_NAME
            ]
            if len(legacy) > 1:
                raise FeishuBaseError(
                    "Multiple legacy inventory tables were found"
                )
            if legacy:
                table_id = str(
                    legacy[0].get("table_id")
                    or legacy[0].get("id")
                    or ""
                )
                if not table_id:
                    raise FeishuBaseError(
                        "Feishu table listing response was invalid"
                    )
                self._request(
                    "PATCH",
                    f"{path}/{table_id}",
                    json={"name": table_name},
                )
                return table_id

        desired = self._desired_specs(current_month, next_month)
        payload = self._request(
            "POST",
            path,
            json={
                "name": table_name,
                "fields": [spec for _, spec in desired],
            },
        )
        data = self._data(payload, "Feishu create table response was invalid")
        table = data.get("table", data)
        try:
            return str(table.get("table_id") or table["id"])
        except (KeyError, TypeError, AttributeError):
            raise FeishuBaseError(
                "Feishu create table response was invalid"
            ) from None

    def _validate_inventory_fields(
        self,
        base_token: str,
        table_id: str,
        current_month: str,
        next_month: str,
        saved_ids: dict[str, str],
    ) -> dict[str, str]:
        path = f"/base/v3/bases/{base_token}/tables/{table_id}/fields"
        fields = self._offset_items(
            path,
            limit=100,
            invalid_message="Feishu field listing response was invalid",
            collection_key="fields",
        )
        desired = self._desired_specs(current_month, next_month)
        self._reject_ambiguous_fields(fields, desired)
        if self._is_month_rollover(fields, current_month):
            self._reset_processing_status(base_token, table_id)
        result: dict[str, str] = {}
        used_ids: set[str] = set()

        for key, spec in desired:
            field = self._select_field(key, spec, fields, saved_ids, used_ids)
            if field is None:
                if key not in {
                    "current_month_sales",
                    "following_target",
                    "in_transit",
                    "overseas",
                    "estimated_stockout_date",
                    "system_notice",
                    "remark",
                }:
                    raise FeishuBaseError(
                        f"Inventory Base field is missing: {spec['name']}"
                    )
                created = self._request(
                    "POST",
                    path,
                    json=spec,
                )
                created_data = self._data(
                    created,
                    "Feishu create field response was invalid",
                )
                field = created_data.get("field", created_data)
                if not isinstance(field, dict):
                    raise FeishuBaseError(
                        "Feishu create field response was invalid"
                    )
            field_id = self._field_id(field)
            if key == "status" and self._is_legacy_status_field(field):
                self._request("PUT", f"{path}/{field_id}", json=spec)
                field = {**field, **spec}
            if key in {
                "current_target", "next_target", "following_target", "required"
            } and (
                field.get("name") != spec["name"]
            ):
                self._request("PUT", f"{path}/{field_id}", json=spec)
                field = {**field, **spec}
            if key == "in_transit" and (
                field.get("name") != spec["name"]
            ):
                self._request("PUT", f"{path}/{field_id}", json=spec)
                field = {**field, **spec}
            self._assert_field_matches(field, spec)
            result[key] = field_id
            used_ids.add(field_id)
        return result

    @staticmethod
    def _is_month_rollover(
        fields: list[dict], current_month: str
    ) -> bool:
        candidates = [
            field for field in fields
            if str(field.get("name", "")).startswith("当前月计划")
        ]
        if not candidates:
            return False
        name = str(candidates[0].get("name", ""))
        match = re.fullmatch(
            r"当前月计划（(\d{4}-(?:0[1-9]|1[0-2]))）",
            name,
        )
        if match is None:
            raise FeishuBaseError(
                "Inventory Base field schema mismatch: 当前月计划"
            )
        return match.group(1) != current_month

    def _reset_processing_status(
        self, base_token: str, table_id: str
    ) -> None:
        metadata = BaseMetadata(base_token, table_id, "")
        records = self.list_inventory_records(metadata)
        path = self._table_path(metadata, "records")
        fields = {
            "处理状态": "待处理",
            "处理完成时间": None,
        }
        for offset in range(0, len(records), MAX_BATCH):
            chunk = records[offset:offset + MAX_BATCH]
            self._request(
                "POST",
                f"{path}/batch_update",
                json={"update_records": {
                    record.record_id: fields for record in chunk
                }},
            )

    @staticmethod
    def _is_legacy_status_field(field: dict) -> bool:
        options = field.get("options")
        return (
            field.get("name") == "处理状态"
            and field.get("type") == "select"
            and field.get("multiple") is False
            and isinstance(options, list)
            and [item.get("name") for item in options] == [
                "待处理",
                "已完成",
            ]
        )

    def _ensure_inventory_view_order(
        self,
        base_token: str,
        table_id: str,
        current_month: str,
        next_month: str,
    ) -> None:
        path = (
            f"/base/v3/bases/{base_token}/tables/{table_id}/views"
        )
        views = self._offset_items(
            path,
            limit=100,
            invalid_message="Feishu view listing response was invalid",
            collection_key="views",
        )
        grid_views = [
            view for view in views
            if view.get("type") in {None, "grid"}
        ]
        if not grid_views:
            raise FeishuBaseError(
                "Inventory Base has no grid view for field ordering"
            )
        visible_fields = [
            spec["name"]
            for _, spec in self._desired_specs(current_month, next_month)
        ]
        for view in grid_views:
            view_id = view.get("view_id") or view.get("id")
            if not view_id:
                raise FeishuBaseError(
                    "Feishu view listing response was invalid"
                )
            self._request(
                "PUT",
                f"{path}/{view_id}/visible_fields",
                json={"visible_fields": visible_fields},
            )

    def _reject_ambiguous_fields(
        self,
        fields: list[dict],
        desired: tuple[tuple[str, dict], ...],
    ) -> None:
        for key, spec in desired:
            if key == "current_target":
                matches = [
                    field for field in fields
                    if str(field.get("name", "")).startswith("当前月计划")
                ]
            elif key == "next_target":
                matches = [
                    field for field in fields
                    if str(field.get("name", "")).startswith("下月计划")
                ]
            elif key == "following_target":
                matches = [
                    field for field in fields
                    if str(field.get("name", "")).startswith("下下月计划")
                ]
            elif key == "in_transit":
                matches = [
                    field for field in fields
                    if field.get("name") in {"在途数量", "运输途中"}
                ]
            else:
                matches = [
                    field for field in fields
                    if field.get("name") == spec["name"]
                ]
            if len(matches) > 1:
                raise FeishuBaseError(
                    f"Multiple Inventory Base fields were found: {spec['name']}"
                )

    def _select_field(
        self,
        key: str,
        spec: dict,
        fields: list[dict],
        saved_ids: dict[str, str],
        used_ids: set[str],
    ) -> dict | None:
        saved_id = saved_ids.get(key)
        if key == "in_transit" and not saved_id:
            saved_id = saved_ids.get("delivering")
        if saved_id:
            saved_matches = [
                field for field in fields
                if self._field_id(field) == saved_id
            ]
            if len(saved_matches) != 1:
                raise FeishuBaseError(
                    f"Inventory Base field id is invalid for {key}"
                )
            return saved_matches[0]

        exact = [
            field for field in fields
            if field.get("name") == spec["name"]
            and self._field_id(field) not in used_ids
        ]
        if len(exact) > 1:
            raise FeishuBaseError(
                f"Multiple Inventory Base fields were found: {spec['name']}"
            )
        if exact:
            return exact[0]
        if key == "in_transit":
            legacy = [
                field for field in fields
                if field.get("name") == "运输途中"
                and self._field_id(field) not in used_ids
            ]
            if len(legacy) > 1:
                raise FeishuBaseError(
                    "Multiple Inventory Base fields were found: 运输途中"
                )
            return legacy[0] if legacy else None
        if key not in {"current_target", "next_target", "following_target"}:
            return None
        prefix = {
            "current_target": "当前月计划",
            "next_target": "下月计划",
            "following_target": "下下月计划",
        }[key]
        candidates = [
            field for field in fields
            if str(field.get("name", "")).startswith(prefix)
            and self._field_id(field) not in used_ids
        ]
        if len(candidates) > 1:
            raise FeishuBaseError(
                f"Multiple Inventory Base month fields were found: {prefix}"
            )
        return candidates[0] if candidates else None

    def _assert_field_matches(self, field: dict, spec: dict) -> None:
        if field.get("name") != spec["name"] or field.get("type") != spec["type"]:
            raise FeishuBaseError(
                f"Inventory Base field schema mismatch: {spec['name']}"
            )
        if "multiple" in spec and bool(field.get("multiple", True)) != spec["multiple"]:
            raise FeishuBaseError(
                f"Inventory Base field schema mismatch: {spec['name']}"
            )
        if "style" in spec:
            style = field.get("style") or {}
            if any(style.get(key) != value for key, value in spec["style"].items()):
                raise FeishuBaseError(
                    f"Inventory Base field schema mismatch: {spec['name']}"
                )
        if "options" in spec:
            options = field.get("options") or []
            actual_names = [item.get("name") for item in options]
            expected_names = [item["name"] for item in spec["options"]]
            if (
                len(actual_names) != len(expected_names)
                or set(actual_names) != set(expected_names)
            ):
                raise FeishuBaseError(
                    f"Inventory Base field schema mismatch: {spec['name']}"
                )

    def _ensure_workflows(
        self,
        base_token: str,
        table_name: str = TABLE_NAME,
        workflow_suffix: str = "",
    ) -> dict[str, str]:
        path = f"/base/v3/bases/{base_token}/workflows"
        workflows: list[dict] = []
        page_token: str | None = None
        while True:
            body: dict[str, object] = {"page_size": 100}
            if page_token:
                body["page_token"] = page_token
            payload = self._request("POST", f"{path}/list", json=body)
            data = self._data(
                payload, "Feishu workflow listing response was invalid"
            )
            page = data.get("items", data.get("workflows", []))
            if not isinstance(page, list):
                raise FeishuBaseError(
                    "Feishu workflow listing response was invalid"
                )
            workflows.extend(page)
            if not data.get("has_more"):
                break
            next_token = data.get("next_page_token") or data.get("page_token")
            if not next_token:
                raise FeishuBaseError(
                    "Feishu workflow listing response was invalid"
                )
            page_token = str(next_token)
        suffix = f"-{workflow_suffix}" if workflow_suffix else ""
        desired = (
            ("complete", f"{COMPLETION_WORKFLOW}{suffix}", completion_workflow_body),
            ("reopen", f"{REOPEN_WORKFLOW}{suffix}", reopen_workflow_body),
            ("ignored", f"{IGNORED_WORKFLOW}{suffix}", ignored_workflow_body),
        )
        result: dict[str, str] = {}
        for key, title, body_builder in desired:
            matches = [
                item for item in workflows if item.get("title") == title
            ]
            if len(matches) > 1:
                raise FeishuBaseError(
                    f"Multiple inventory workflows were found: {title}"
                )
            if matches:
                workflow = matches[0]
            else:
                created = self._request(
                    "POST",
                    path,
                    json=body_builder(
                        uuid4().hex,
                        table_name,
                        workflow_suffix,
                    ),
                )
                created_data = self._data(
                    created, "Feishu create workflow response was invalid"
                )
                workflow = created_data.get("workflow", created_data)
            workflow_id = self._workflow_id(workflow)
            status = str(
                workflow.get("status", workflow.get("state", ""))
            ).lower()
            enabled = (
                workflow.get("enabled") is True
                or status in {"enabled", "enable", "active", "running"}
            )
            if not enabled:
                self._request(
                    "PATCH", f"{path}/{workflow_id}/enable", json={}
                )
            result[key] = workflow_id
        return result

    def _desired_specs(
        self, current_month: str, next_month: str
    ) -> tuple[tuple[str, dict], ...]:
        year, month = map(int, next_month.split("-"))
        following_month = (
            f"{year + 1:04d}-01" if month == 12
            else f"{year:04d}-{month + 1:02d}"
        )
        result = []
        for key, original in FIELD_SPECS:
            spec = deepcopy(original)
            if key == "current_target":
                spec["name"] = f"当前月计划（{current_month}）"
            elif key == "next_target":
                spec["name"] = f"下月计划（{next_month}）"
            elif key == "following_target":
                spec["name"] = f"下下月计划（{following_month}）"
            result.append((key, spec))
        return tuple(result)

    def _offset_items(
        self,
        path: str,
        limit: int,
        invalid_message: str,
        collection_key: str,
    ) -> list[dict]:
        items: list[dict] = []
        offset = 0
        while True:
            payload = self._request(
                "GET", path, params={"limit": limit, "offset": offset}
            )
            data = self._data(payload, invalid_message)
            page = data.get(collection_key)
            if not isinstance(page, list) or not all(
                isinstance(item, dict) for item in page
            ):
                raise FeishuBaseError(invalid_message)
            items.extend(page)
            if not data.get("has_more"):
                return items
            offset += limit

    def _table_path(self, metadata: BaseMetadata, suffix: str) -> str:
        return (
            f"/base/v3/bases/{metadata.base_token}/tables/"
            f"{metadata.table_id}/{suffix}"
        )

    @staticmethod
    def _decode_record_page(data: Mapping) -> list[RemoteAlertRecord]:
        invalid = "Feishu record listing response was invalid"
        rows = data.get("data")
        fields = data.get("fields")
        field_ids = data.get("field_id_list")
        record_ids = data.get("record_id_list")
        if not all(isinstance(value, list) for value in (
            rows, fields, field_ids, record_ids
        )):
            raise FeishuBaseError(invalid)
        if len(fields) != len(field_ids) or len(rows) != len(record_ids):
            raise FeishuBaseError(invalid)
        if not all(isinstance(name, str) for name in fields):
            raise FeishuBaseError(invalid)

        records: list[RemoteAlertRecord] = []
        for record_id, row in zip(record_ids, rows, strict=True):
            if not record_id or not isinstance(row, list):
                raise FeishuBaseError(invalid)
            if len(row) != len(fields):
                raise FeishuBaseError(invalid)
            records.append(RemoteAlertRecord(
                str(record_id), dict(zip(fields, row, strict=True))
            ))
        return records

    @staticmethod
    def _field_id(field: Mapping) -> str:
        value = field.get("field_id") or field.get("id")
        if not value:
            raise FeishuBaseError("Feishu field listing response was invalid")
        return str(value)

    @staticmethod
    def _workflow_id(workflow: Mapping) -> str:
        value = workflow.get("workflow_id") or workflow.get("id")
        if not value:
            raise FeishuBaseError(
                "Feishu workflow response was invalid"
            )
        return str(value)

    @staticmethod
    def _data(payload: dict, message: str) -> dict:
        data = payload.get("data")
        if not isinstance(data, dict):
            raise FeishuBaseError(message)
        return data

    def _get_tenant_token(self) -> str:
        now = time.monotonic()
        if self._tenant_token and now < self._tenant_token_expires_at:
            return self._tenant_token
        try:
            response = execute_with_retry(
                self._request_token,
                policy=RetryPolicy(idempotent=True),
                service="feishu",
                operation_name="base_token",
                sleep=self._sleep,
            )
            payload = response.json()
            if payload.get("code") != 0:
                context = safe_http_response_context(response)
                raise FeishuBaseError(
                    f"Feishu authentication was rejected ({context})"
                )
            token = str(payload["tenant_access_token"])
            expires_in = int(payload.get("expire", 7200))
        except FeishuBaseError:
            raise
        except (
            httpx.HTTPError,
            RetryExhausted,
            ValueError,
            KeyError,
            TypeError,
        ) as exc:
            context = safe_http_error_context(exc)
            suffix = f" ({context})" if context else ""
            raise FeishuBaseError(
                f"Feishu authentication failed{suffix}"
            ) from exc
        self._tenant_token = token
        self._tenant_token_expires_at = now + max(0, expires_in - 60)
        return token

    def _request_token(self) -> httpx.Response:
        response = self._client.post(
            f"{self._BASE_URL}/auth/v3/tenant_access_token/internal",
            json={"app_id": self._app_id, "app_secret": self._app_secret},
        )
        response.raise_for_status()
        return response

    @staticmethod
    def _safe_message(code: object) -> str:
        return SAFE_FEISHU_MESSAGES.get(code, "[REDACTED]")[
            :MAX_LOG_MESSAGE
        ]

    def _request(self, method: str, path: str, **kwargs) -> dict:
        operation = _operation_name(method, path)
        safe_transport_errors = (
            httpx.ConnectError,
            httpx.ConnectTimeout,
            httpx.PoolTimeout,
        )
        ambiguous_transport_errors = (
            httpx.ReadError,
            httpx.ReadTimeout,
            httpx.WriteError,
            httpx.WriteTimeout,
        )
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                response = execute_with_retry(
                    lambda: self._client.request(
                        method,
                        f"{self._BASE_URL}{path}",
                        headers={
                            "Authorization": (
                                f"Bearer {self._get_tenant_token()}"
                            )
                        },
                        **kwargs,
                    ),
                    policy=RetryPolicy(
                        max_attempts=1,
                        idempotent=False,
                    ),
                    service="feishu",
                    operation_name=operation,
                    sleep=self._sleep,
                )
            except FeishuBaseError:
                raise
            except safe_transport_errors:
                if attempt < MAX_ATTEMPTS:
                    LOGGER.warning(
                        "Transient Feishu Base failure: "
                        "operation=%s attempt=%d/%d "
                        "transport_error=true",
                        operation,
                        attempt,
                        MAX_ATTEMPTS,
                    )
                    self._sleep(RETRY_DELAYS[attempt - 1])
                    continue
                raise FeishuBaseError(
                    "Feishu Base request failed: "
                    f"operation={operation} transport_error "
                    "retries_exhausted"
                ) from None
            except ambiguous_transport_errors:
                retryable = operation not in NON_IDEMPOTENT_OPERATIONS
                if retryable and attempt < MAX_ATTEMPTS:
                    LOGGER.warning(
                        "Transient Feishu Base failure: "
                        "operation=%s attempt=%d/%d "
                        "transport_error=true",
                        operation,
                        attempt,
                        MAX_ATTEMPTS,
                    )
                    self._sleep(RETRY_DELAYS[attempt - 1])
                    continue
                exhausted = (
                    " retries_exhausted" if retryable else ""
                )
                raise FeishuBaseError(
                    "Feishu Base request failed: "
                    f"operation={operation} transport_error"
                    f"{exhausted}"
                ) from None
            except httpx.HTTPError:
                raise FeishuBaseError(
                    "Feishu Base request failed: "
                    f"operation={operation} transport_error"
                ) from None

            log_id = _log_id(response)
            http_status = response.status_code
            if http_status >= 400:
                retryable = (
                    _is_transient_http_status(http_status)
                    and not (
                        500 <= http_status <= 599
                        and operation in NON_IDEMPOTENT_OPERATIONS
                    )
                )
                if retryable and attempt < MAX_ATTEMPTS:
                    LOGGER.warning(
                        "Transient Feishu Base failure: "
                        "operation=%s attempt=%d/%d "
                        "http_status=%d log_id=%s",
                        operation,
                        attempt,
                        MAX_ATTEMPTS,
                        http_status,
                        log_id,
                    )
                    self._sleep(RETRY_DELAYS[attempt - 1])
                    continue
                suffix = f" log_id={log_id}" if log_id else ""
                exhausted = (
                    " retries_exhausted" if retryable else ""
                )
                raise FeishuBaseError(
                    "Feishu Base request failed: "
                    f"operation={operation} "
                    f"http_status={http_status}{suffix}{exhausted}"
                )

            try:
                payload = response.json()
            except ValueError:
                suffix = f" log_id={log_id}" if log_id else ""
                raise FeishuBaseError(
                    "Feishu Base request failed: "
                    f"operation={operation} invalid_response{suffix}"
                ) from None

            if not isinstance(payload, dict) or payload.get("code") != 0:
                code = (
                    payload.get("code")
                    if isinstance(payload, dict)
                    else None
                )
                log_id = _log_id(response, payload)
                retryable = code in TRANSIENT_FEISHU_CODES
                safe_message = self._safe_message(code)
                if retryable and attempt < MAX_ATTEMPTS:
                    LOGGER.warning(
                        "Transient Feishu Base failure: "
                        "operation=%s attempt=%d/%d "
                        "code=%s msg=%s log_id=%s",
                        operation,
                        attempt,
                        MAX_ATTEMPTS,
                        code,
                        safe_message,
                        log_id,
                    )
                    self._sleep(RETRY_DELAYS[attempt - 1])
                    continue
                suffix = f" log_id={log_id}" if log_id else ""
                exhausted = (
                    " retries_exhausted" if retryable else ""
                )
                LOGGER.error(
                    "Feishu Base request rejected: "
                    "operation=%s code=%s msg=%s log_id=%s "
                    "retries_exhausted=%s",
                    operation,
                    code,
                    safe_message,
                    log_id,
                    retryable,
                )
                raise FeishuBaseError(
                    "Feishu Base request rejected: "
                    f"operation={operation} code={code}"
                    f"{suffix}{exhausted}"
                )
            return payload

        raise AssertionError("unreachable")
