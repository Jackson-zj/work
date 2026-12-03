from dataclasses import replace
from datetime import date
from decimal import Decimal
import traceback

import httpx
import pytest

from app.config import Settings


def test_sheet_read_retries_transient_transport_error(tmp_path):
    from app.feishu_sheet import FeishuSheetClient

    drive_calls = 0

    def handler(request):
        nonlocal drive_calls
        if request.url.path.endswith("tenant_access_token/internal"):
            return httpx.Response(200, json={
                "code": 0,
                "tenant_access_token": "token",
                "expire": 7200,
            })
        if request.url.path.endswith("/drive/v1/files"):
            drive_calls += 1
            if drive_calls == 1:
                raise httpx.ConnectError("down", request=request)
            return httpx.Response(200, json={
                "code": 0,
                "data": {"files": [], "has_more": False},
            })
        return httpx.Response(200, json={
            "code": 0,
            "data": {"spreadsheet": {
                "spreadsheet_token": "sheet-token",
                "url": "https://example.test/sheet",
            }},
        })

    client = FeishuSheetClient(
        settings(tmp_path),
        transport=httpx.MockTransport(handler),
        retry_sleep=lambda _seconds: None,
    )
    client._find_existing_inventory_sheet()

    assert drive_calls == 2


def test_sheet_token_http_error_reports_safe_response_context(tmp_path):
    from app.feishu_sheet import FeishuSheetClient, FeishuSheetError

    transport = httpx.MockTransport(lambda request: httpx.Response(
        400,
        headers={"x-tt-logid": "trace_SHEET-1"},
        json={"code": 47001, "msg": "鉴权错误 secret=hidden"},
    ))

    with pytest.raises(FeishuSheetError) as error:
        FeishuSheetClient(
            settings(tmp_path), transport=transport
        )._find_existing_inventory_sheet()

    text = str(error.value)
    assert "HTTP 400" in text
    assert "code=47001" in text
    assert "log_id=trace_SHEET-1" in text
    assert "hidden" not in text


def test_sheet_business_rejection_reports_safe_response_context(tmp_path):
    from app.feishu_sheet import FeishuSheetClient, FeishuSheetError

    def handler(request):
        if request.url.path.endswith("tenant_access_token/internal"):
            return httpx.Response(200, json={
                "code": 0,
                "tenant_access_token": "token",
                "expire": 7200,
            })
        return httpx.Response(
            403,
            headers={"x-tt-logid": "trace_SHEET-2"},
            json={"code": 47002, "msg": "权限错误 open_id=hidden"},
        )

    with pytest.raises(FeishuSheetError) as error:
        FeishuSheetClient(
            settings(tmp_path), transport=httpx.MockTransport(handler)
        )._find_existing_inventory_sheet()

    text = str(error.value)
    assert "HTTP 403" in text
    assert "code=47002" in text
    assert "log_id=trace_SHEET-2" in text
    assert "权限错误" in text
    assert "hidden" not in text
from app.models import InventoryEvaluation, ListingStock, ProductKey, SalesPlan
from app.state_store import SheetMetadata


def settings(tmp_path):
    return Settings(
        "https://example.test", 1536, "saihe-id", "saihe-secret",
        "https://example.test/hook", "cli_test", "app-secret", "folder-token",
        sales_plan_file_path=tmp_path / "plan.xlsx",
        state_db_path=tmp_path / "state.db",
    )


def evaluation(operator="张三", asin="B", sku="SKU-2"):
    key = ProductKey(asin, "PLAN-SKU")
    plan = SalesPlan(
        key, operator, "商品名称", {"2026-08": Decimal("100"), "2026-09": Decimal("60")}, (3,)
    )
    listing = ListingStock(
        ProductKey(asin, sku), 1, 9, "Amazon-US",
        Decimal("50"), Decimal("20"), Decimal("10"),
    )
    return InventoryEvaluation(
        plan, listing, "2026-08", "2026-09", Decimal("100"), Decimal("60"),
        Decimal("160"), Decimal("80"), Decimal("80"),
        in_transit_stock=Decimal("30"),
        estimated_stockout_date=date(2026, 8, 17),
        following_month="2026-10",
        following_target=Decimal("40"),
    )


def test_build_inventory_sheet_values_has_thirteen_columns_and_stable_order():
    from app.feishu_sheet import build_inventory_sheet_values

    values = build_inventory_sheet_values([
        evaluation("李四", "A", "SKU-1"),
        evaluation("张三", "B", "SKU-2"),
        evaluation("张三", "A", "SKU-3"),
    ])

    assert values[0] == [
        "商品", "ASIN", "自定义 SKU", "运营", "当前月计划（2026-08）",
        "下月计划（2026-09）", "下下月计划（2026-10）", "三月计划合计", "可用库存", "在途数量",
        "可支撑库存", "预计缺口", "预计断货日期",
    ]
    assert [row[1:4] for row in values[1:]] == [
        ["A", "SKU-3", "张三"],
        ["B", "SKU-2", "张三"],
        ["A", "SKU-1", "李四"],
    ]
    assert values[1][4:] == [
        100, 60, 40, 160, 50, 30, 80, 80, "2026-08-17",
    ]
    assert all(len(row) == 13 for row in values)


def test_build_inventory_sheet_values_writes_half_up_rounded_integers():
    from app.feishu_sheet import build_inventory_sheet_values

    value = evaluation()
    value = replace(
        value,
        listing=replace(
            value.listing,
            available_inventory=Decimal("0.4"),
            delivering=Decimal("0.5"),
            purchasing=Decimal("0.6"),
        ),
        current_target=Decimal("12.4"),
        next_target=Decimal("12.5"),
        following_target=Decimal("12.6"),
        required_stock=Decimal("12.6"),
        in_transit_stock=Decimal("1.1"),
        support_stock=Decimal("99.49"),
        shortage=Decimal("99.50"),
    )

    row = build_inventory_sheet_values([value])[1]

    assert row[:4] == ["商品名称", "B", "SKU-2", "张三"]
    assert row[4:] == [12, 13, 13, 13, 0, 1, 99, 100, "2026-08-17"]
    assert all(type(cell) is int for cell in row[4:12])


def test_build_inventory_sheet_values_keeps_header_when_empty():
    from app.feishu_sheet import build_inventory_sheet_values

    values = build_inventory_sheet_values([], current_month="2026-08", next_month="2026-09")

    assert len(values) == 1
    assert values[0][4:6] == ["当前月计划（2026-08）", "下月计划（2026-09）"]


def test_create_inventory_sheet_uses_shared_folder_and_default_sheet(tmp_path):
    from app.feishu_sheet import FeishuSheetClient

    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={"code": 0, "tenant_access_token": "tenant-token", "expire": 7200})
        if request.url.path == "/open-apis/drive/v1/files":
            return httpx.Response(200, json={"code": 0, "data": {"files": [], "has_more": False}})
        if request.url.path == "/open-apis/sheets/v3/spreadsheets":
            return httpx.Response(200, json={"code": 0, "data": {"spreadsheet": {
                "spreadsheet_token": "spreadsheet-token", "url": "https://example.test/sheets/one"
            }}})
        return httpx.Response(200, json={"code": 0, "data": {"sheets": [{"sheet_id": "sheet-id", "index": 0}]}})

    result = FeishuSheetClient(settings(tmp_path), httpx.MockTransport(handler)).create_inventory_sheet()

    assert result == SheetMetadata(
        "spreadsheet-token", "sheet-id", "https://example.test/sheets/one", 0
    )
    assert requests[2].url.params.get("folder_token") is None
    assert "folder-token" in requests[2].read().decode()
    assert requests[3].headers["Authorization"] == "Bearer tenant-token"


def test_create_inventory_sheet_reuses_unique_existing_sheet(tmp_path):
    from app.feishu_sheet import FeishuSheetClient

    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={
                "code": 0, "tenant_access_token": "token", "expire": 7200,
            })
        if request.url.path == "/open-apis/drive/v1/files":
            return httpx.Response(200, json={"code": 0, "data": {
                "files": [{
                    "name": "库存预警汇总", "type": "sheet", "token": "existing-book",
                    "url": "https://example.test/existing",
                }],
                "has_more": False,
            }})
        return httpx.Response(200, json={"code": 0, "data": {
            "sheets": [{
                "sheet_id": "sheet-id", "index": 0,
                "grid_properties": {"row_count": 101},
            }],
        }})

    result = FeishuSheetClient(
        settings(tmp_path), httpx.MockTransport(handler)
    ).create_inventory_sheet()

    assert result == SheetMetadata(
        "existing-book", "sheet-id", "https://example.test/existing", 0,
        cleanup_high_water=100,
    )
    assert not any(
        request.method == "POST" and request.url.path == "/open-apis/sheets/v3/spreadsheets"
        for request in requests
    )


def test_replace_inventory_rows_writes_snapshot_then_clears_old_tail(tmp_path):
    from app.feishu_sheet import FeishuSheetClient

    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={"code": 0, "tenant_access_token": "token", "expire": 7200})
        return httpx.Response(200, json={"code": 0, "data": {}})

    client = FeishuSheetClient(settings(tmp_path), httpx.MockTransport(handler))
    metadata = SheetMetadata(
        "book", "sheet", "https://example.test/book", 4,
        cleanup_high_water=6,
    )
    values = [["header"] * 13, ["current"] * 13]

    updated = client.replace_inventory_rows(metadata, values)

    assert updated.data_rows == 1
    assert updated.cleanup_high_water == 0
    assert requests[1].method == "PUT"
    assert requests[1].url.path.endswith("/spreadsheets/book/values")
    assert requests[1].read().decode().find("sheet!A1:M2") >= 0
    assert requests[2].method == "PUT"
    assert requests[2].url.path.endswith("/spreadsheets/book/values")
    assert requests[2].read().decode().find("sheet!A3:M7") >= 0
    assert "current" not in requests[2].read().decode()


def test_sheet_error_does_not_expose_credentials_or_response(tmp_path):
    from app.feishu_sheet import FeishuSheetClient, FeishuSheetError

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={
                "code": 0, "tenant_access_token": "token", "expire": 7200,
            })
        return httpx.Response(400, text="app-secret folder-token private-product-data")

    with pytest.raises(FeishuSheetError) as error:
        FeishuSheetClient(
            settings(tmp_path), httpx.MockTransport(handler)
        ).replace_inventory_rows(
            SheetMetadata(
                "private-spreadsheet-token", "sheet", "https://example.test/book", 0
            ),
                [["header"] * 13],
        )

    rendered = str(error.value)
    assert "app-secret" not in rendered
    assert "folder-token" not in rendered
    assert "private-product-data" not in rendered
    formatted = "".join(traceback.format_exception(error.value))
    assert "private-product-data" not in formatted
    assert "private-spreadsheet-token" not in formatted


def test_replace_inventory_rows_chunks_requests_at_five_thousand_rows(tmp_path):
    from app.feishu_sheet import FeishuSheetClient

    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={
                "code": 0, "tenant_access_token": "token", "expire": 7200,
            })
        return httpx.Response(200, json={"code": 0, "data": {}})

    values = [[str(index)] * 13 for index in range(5002)]
    metadata = SheetMetadata("book", "sheet", "https://example.test/book", 0)

    updated = FeishuSheetClient(
        settings(tmp_path), httpx.MockTransport(handler)
    ).replace_inventory_rows(metadata, values)

    assert updated.data_rows == 5001
    assert len(requests) == 3
    assert "sheet!A1:M5000" in requests[1].read().decode()
    assert "sheet!A5001:M5002" in requests[2].read().decode()
