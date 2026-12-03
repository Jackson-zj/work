from __future__ import annotations

from dataclasses import replace
from collections.abc import Callable
from decimal import Decimal, ROUND_HALF_UP
import time

import httpx

from app.config import Settings
from app.http_retry import (
    RetryExhausted,
    RetryPolicy,
    execute_with_retry,
    safe_http_error_context,
    safe_http_response_context,
)


_TRANSIENT_HTTP_STATUSES = {408, 429, 500, 502, 503, 504}
from app.models import InventoryEvaluation
from app.state_store import SheetMetadata


SheetCell = str | int


class FeishuSheetError(RuntimeError):
    pass


def _to_sheet_integer(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def build_inventory_sheet_values(
    evaluations: list[InventoryEvaluation],
    current_month: str | None = None,
    next_month: str | None = None,
    following_month: str | None = None,
) -> list[list[SheetCell]]:
    if evaluations:
        current_month = evaluations[0].current_month
        next_month = evaluations[0].next_month
        following_month = evaluations[0].following_month
    if current_month is None or next_month is None:
        raise ValueError("months are required for an empty inventory snapshot")
    if following_month is None:
        year, month = map(int, next_month.split("-"))
        following_month = (
            f"{year + 1:04d}-01" if month == 12
            else f"{year:04d}-{month + 1:02d}"
        )

    rows = [[
        "商品", "ASIN", "自定义 SKU", "运营",
        f"当前月计划（{current_month}）", f"下月计划（{next_month}）",
        f"下下月计划（{following_month}）", "三月计划合计", "可用库存", "在途数量",
        "可支撑库存", "预计缺口", "预计断货日期",
    ]]
    for value in sorted(
        evaluations,
        key=lambda item: (
            item.plan.operator, item.plan.key.asin, item.listing.key.client_sku,
        ),
    ):
        rows.append([
            value.plan.product_name,
            value.plan.key.asin,
            value.listing.key.client_sku,
            value.plan.operator,
            _to_sheet_integer(value.current_target),
            _to_sheet_integer(value.next_target),
            _to_sheet_integer(value.following_target),
            _to_sheet_integer(value.required_stock),
            _to_sheet_integer(value.listing.available_inventory),
            _to_sheet_integer(value.in_transit_stock),
            _to_sheet_integer(value.support_stock),
            _to_sheet_integer(value.shortage),
            (
                value.estimated_stockout_date.isoformat()
                if value.estimated_stockout_date is not None
                else ""
            ),
        ])
    return rows


class FeishuSheetClient:
    _BASE_URL = "https://open.feishu.cn/open-apis"
    _MAX_ROWS_PER_WRITE = 5000
    _TITLE = "库存预警汇总"

    def __init__(
        self,
        settings: Settings,
        transport: httpx.BaseTransport | None = None,
        retry_sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._app_id = settings.feishu_app_id
        self._app_secret = settings.feishu_app_secret
        self._folder_token = settings.feishu_folder_token
        self._client = httpx.Client(transport=transport, timeout=15)
        self._tenant_token: str | None = None
        self._tenant_token_expires_at = 0.0
        self._retry_sleep = retry_sleep

    def create_inventory_sheet(self) -> SheetMetadata:
        existing = self._find_existing_inventory_sheet()
        if existing is not None:
            return self._load_sheet_metadata(*existing, recover_data_rows=True)
        payload = self._request(
            "POST",
            "/sheets/v3/spreadsheets",
            json={
                "title": self._TITLE,
                "folder_token": self._folder_token,
            },
        )
        try:
            spreadsheet = payload["data"]["spreadsheet"]
            spreadsheet_token = str(spreadsheet["spreadsheet_token"])
            url = str(spreadsheet["url"])
        except (KeyError, TypeError):
            raise FeishuSheetError("Feishu create spreadsheet response was invalid") from None

        return self._load_sheet_metadata(spreadsheet_token, url)

    def _find_existing_inventory_sheet(self) -> tuple[str, str] | None:
        matches: list[tuple[str, str]] = []
        page_token: str | None = None
        while True:
            params = {"folder_token": self._folder_token, "page_size": 200}
            if page_token:
                params["page_token"] = page_token
            payload = self._request("GET", "/drive/v1/files", params=params)
            try:
                data = payload["data"]
                files = data.get("files", [])
                for item in files:
                    if item.get("name") == self._TITLE and item.get("type") == "sheet":
                        matches.append((str(item["token"]), str(item["url"])))
                has_more = bool(data.get("has_more", False))
                page_token = str(data["next_page_token"]) if has_more else None
            except (KeyError, TypeError):
                raise FeishuSheetError("Feishu folder listing response was invalid") from None
            if not has_more:
                break
        if len(matches) > 1:
            raise FeishuSheetError("Multiple managed inventory spreadsheets were found")
        return matches[0] if matches else None

    def _load_sheet_metadata(
        self, spreadsheet_token: str, url: str, recover_data_rows: bool = False
    ) -> SheetMetadata:
        sheet_payload = self._request(
            "GET", f"/sheets/v3/spreadsheets/{spreadsheet_token}/sheets/query"
        )
        try:
            sheets = sheet_payload["data"]["sheets"]
            sheet = min(sheets, key=lambda item: int(item.get("index", 0)))
            sheet_id = str(sheet["sheet_id"])
            cleanup_high_water = (
                max(0, int(sheet["grid_properties"]["row_count"]) - 1)
                if recover_data_rows else 0
            )
        except (KeyError, TypeError, ValueError):
            raise FeishuSheetError("Feishu sheet query response was invalid") from None
        if not sheets:
            raise FeishuSheetError("Feishu spreadsheet did not contain a worksheet")
        return SheetMetadata(
            spreadsheet_token, sheet_id, url, 0,
            cleanup_high_water=cleanup_high_water,
        )

    def replace_inventory_rows(
        self, metadata: SheetMetadata, values: list[list[SheetCell]]
    ) -> SheetMetadata:
        if not values or any(len(row) != 13 for row in values):
            raise ValueError("inventory sheet values must contain thirteen columns")
        data_rows = len(values) - 1
        self._write_rows(metadata, 1, values)
        cleanup_high_water = max(metadata.data_rows, metadata.cleanup_high_water)
        if cleanup_high_water > data_rows:
            empty_rows = [[""] * 13 for _ in range(cleanup_high_water - data_rows)]
            self._write_rows(metadata, data_rows + 2, empty_rows)
        return replace(metadata, data_rows=data_rows, cleanup_high_water=0)

    def _write_rows(
        self, metadata: SheetMetadata, start_row: int, rows: list[list[SheetCell]]
    ) -> None:
        for offset in range(0, len(rows), self._MAX_ROWS_PER_WRITE):
            chunk = rows[offset:offset + self._MAX_ROWS_PER_WRITE]
            chunk_start = start_row + offset
            chunk_end = chunk_start + len(chunk) - 1
            self._request(
                "PUT",
                f"/sheets/v2/spreadsheets/{metadata.spreadsheet_token}/values",
                json={"valueRange": {
                    "range": f"{metadata.sheet_id}!A{chunk_start}:M{chunk_end}",
                    "values": chunk,
                }},
            )

    def _get_tenant_token(self) -> str:
        now = time.monotonic()
        if self._tenant_token and now < self._tenant_token_expires_at:
            return self._tenant_token
        try:
            response = execute_with_retry(
                self._request_token,
                policy=RetryPolicy(idempotent=True),
                service="feishu",
                operation_name="sheet_token",
                sleep=self._retry_sleep,
            )
            payload = response.json()
            if payload.get("code") != 0:
                context = safe_http_response_context(response)
                raise FeishuSheetError(
                    f"Feishu authentication was rejected ({context})"
                )
            token = str(payload["tenant_access_token"])
            expires_in = int(payload.get("expire", 7200))
        except FeishuSheetError:
            raise
        except (
            httpx.HTTPError,
            RetryExhausted,
            ValueError,
            KeyError,
            TypeError,
        ):
            raise FeishuSheetError("Feishu authentication failed") from None
        self._tenant_token = token
        self._tenant_token_expires_at = now + max(0, expires_in - 60)
        return token

    def _request_token(self) -> httpx.Response:
        response = self._client.post(
            f"{self._BASE_URL}/auth/v3/tenant_access_token/internal",
            json={"app_id": self._app_id, "app_secret": self._app_secret},
        )
        if response.status_code in _TRANSIENT_HTTP_STATUSES:
            response.raise_for_status()
        return response

    def _request(self, method: str, path: str, **kwargs) -> dict:
        try:
            idempotent = method.upper() in {"GET", "PUT"}
            response = execute_with_retry(
                lambda: self._request_once(method, path, kwargs),
                policy=RetryPolicy(idempotent=idempotent),
                service="feishu",
                operation_name="spreadsheet",
                sleep=self._retry_sleep,
            )
            payload = response.json()
        except FeishuSheetError:
            raise
        except (httpx.HTTPError, RetryExhausted, ValueError) as exc:
            context = safe_http_error_context(exc)
            suffix = f" ({context})" if context else ""
            raise FeishuSheetError(
                f"Feishu spreadsheet request failed{suffix}"
            ) from exc
        if payload.get("code") != 0:
            context = safe_http_response_context(response)
            raise FeishuSheetError(
                f"Feishu spreadsheet request was rejected ({context})"
            )
        return payload

    def _request_once(
        self, method: str, path: str, kwargs: dict
    ) -> httpx.Response:
        response = self._client.request(
            method,
            f"{self._BASE_URL}{path}",
            headers={"Authorization": f"Bearer {self._get_tenant_token()}"},
            **kwargs,
        )
        if response.status_code in _TRANSIENT_HTTP_STATUSES:
            response.raise_for_status()
        return response
