from dataclasses import replace
from datetime import date
from decimal import Decimal
import json
import traceback

import httpx
import pytest

from app.config import Settings
from app.models import InventoryEvaluation, ListingStock, ProductKey, SalesPlan


def evaluation():
    key = ProductKey("B0192VWSSY", "WD0000008")
    plan = SalesPlan(key, "沈涛", "48片叠叠高", {"2026-08": Decimal("20986"), "2026-09": Decimal("13491")}, (3,))
    listing = ListingStock(key, 1, 9, "Amazon-US", Decimal("10000"), Decimal("8000"), Decimal("5000"))
    return InventoryEvaluation(
        plan, listing, "2026-08", "2026-09", Decimal("20986"),
        Decimal("13491"), Decimal("34477"), Decimal("23000"),
        Decimal("11477"), in_transit_stock=Decimal("13000"),
        estimated_stockout_date=date(2026, 8, 17),
        following_month="2026-10", following_target=Decimal("12000"),
    )


def test_shortage_message_contains_formula_components():
    from app.notifier import format_inventory_message
    text = format_inventory_message(evaluation(), "OPEN")
    assert "可用库存：10,000" in text
    assert "在途数量：13,000" in text
    assert "运输途中：" not in text
    assert "采购中：" not in text
    assert "预计缺口：11,477" in text
    assert "下下月计划：2026-10，12,000" in text
    assert "三月计划合计：34,477" in text
    assert "预计断货日期：2026-08-17" in text


def test_shortage_message_shows_no_date_when_forecast_is_blank():
    from app.notifier import format_inventory_message

    text = format_inventory_message(
        replace(evaluation(), estimated_stockout_date=None),
        "OPEN",
    )

    assert "预计断货日期：暂无" in text


def test_inventory_message_uses_api_client_sku():
    from app.notifier import format_inventory_message

    value = evaluation()
    api_listing = ListingStock(
        ProductKey(value.plan.key.asin, "API-SKU"), 1, 9, "Amazon-US",
        Decimal("10000"), Decimal("8000"), Decimal("5000"),
    )
    value = InventoryEvaluation(
        value.plan, api_listing, value.current_month, value.next_month,
        value.current_target, value.next_target, value.required_stock,
        value.support_stock, value.shortage,
    )

    text = format_inventory_message(value, "OPEN")

    assert "自定义SKU：API-SKU" in text
    assert "自定义SKU：WD0000008" not in text


def test_webhook_failure_raises_sanitized_error():
    from app.notifier import FeishuNotifier, NotificationError
    webhook = "https://example.test/secret-hook"
    settings = Settings("https://example.test", 1536, "id", "secret", webhook)
    transport = httpx.MockTransport(lambda request: httpx.Response(500, text="failure"))
    with pytest.raises(NotificationError) as error:
        FeishuNotifier(settings, transport=transport).send_text("message")
    assert webhook not in str(error.value)
    assert webhook not in "".join(traceback.format_exception(error.value))


def test_summary_sends_blue_card_with_black_metrics_and_sheet_button():
    requests = []
    settings = Settings(
        "https://example.test", 1536, "id", "secret", "https://example.test/hook"
    )
    transport = httpx.MockTransport(
        lambda request: requests.append(request) or httpx.Response(200, json={"code": 0})
    )

    from app.notification_delivery import DeliveryReport
    from app.notifier import FeishuNotifier

    FeishuNotifier(settings, transport=transport).send_inventory_summary(
        12,
        "https://example.test/sheet",
        DeliveryReport(3, 2, 2, 0, 1),
    )

    body = json.loads(requests[0].content)
    assert body["msg_type"] == "interactive"
    card = body["card"]
    assert card["schema"] == "2.0"
    assert card["header"]["title"]["content"] == "二部库存预警日报"
    assert card["header"]["template"] == "blue"
    assert card["header"]["icon"] == {
        "tag": "standard_icon",
        "token": "bell_outlined",
        "color": "blue",
    }
    metrics = card["body"]["elements"][0]["columns"]
    assert [
        item["elements"][0]["content"] for item in metrics
    ] == [
        "## 12",
        "## 3",
        "## 2",
        "## <font color='green'>2</font>",
        "## <font color='red'>0</font>",
    ]
    assert all(
        "<font" not in item["elements"][0]["content"]
        for item in metrics[:3]
    )
    button = card["body"]["elements"][-1]
    assert button["behaviors"] == [{
        "type": "open_url",
        "default_url": "https://example.test/sheet",
    }]


def test_pending_inventory_card_contains_count_and_base_link():
    from app.notifier import build_pending_inventory_card

    card = build_pending_inventory_card(
        3, "https://example.test/base"
    )

    assert card["schema"] == "2.0"
    assert card["header"]["template"] == "yellow"
    assert card["body"]["elements"][0]["content"] == (
        "## <font color='orange'>3</font>\n"
        "<font color='grey'>条库存预警待处理</font>"
    )
    assert card["body"]["elements"][-1]["behaviors"] == [{
        "type": "open_url",
        "default_url": "https://example.test/base",
    }]


def test_tail_takeover_pending_card_keeps_original_style_and_shows_three_tables():
    from app.notifier import build_tail_takeover_pending_card

    card = build_tail_takeover_pending_card(
        6, 7, 5, "https://example.test/base"
    )

    assert card["header"]["template"] == "yellow"
    assert card["header"]["icon"] == {
        "tag": "standard_icon",
        "token": "bell_outlined",
        "color": "orange",
    }
    assert card["config"]["width_mode"] == "compact"
    assert card["header"]["title"]["content"] == "待处理库存预警"
    assert card["config"]["summary"]["content"] == (
        "你有 18 条库存预警待处理"
    )
    columns = card["body"]["elements"][1]["columns"]
    assert [column["elements"][0]["content"] for column in columns] == [
        "## 6", "## 7", "## 5",
    ]
    assert [column["elements"][1]["content"] for column in columns] == [
        "<font color='grey'>二部</font>",
        "<font color='grey'>一部 DE</font>",
        "<font color='grey'>一部 UK</font>",
    ]
    assert card["body"]["elements"][-1]["behaviors"][0][
        "default_url"
    ] == "https://example.test/base"


def direct_settings():
    return Settings(
        "https://example.test",
        1536,
        "client",
        "client-secret",
        "https://example.test/hook",
        feishu_app_id="app-id",
        feishu_app_secret="app-secret",
    )


def test_sends_application_message_to_open_id_and_reuses_token(
    monkeypatch,
):
    from app.notifier import FeishuNotifier

    requests = []
    monkeypatch.setattr(
        "app.notifier.time.monotonic", lambda: 100.0
    )

    def handler(request):
        requests.append(request)
        if request.url.path.endswith(
            "/auth/v3/tenant_access_token/internal"
        ):
            return httpx.Response(200, json={
                "code": 0,
                "tenant_access_token": "tenant-token",
                "expire": 7200,
            })
        message_number = sum(
            item.url.path.endswith("/im/v1/messages")
            for item in requests
        )
        return httpx.Response(200, json={
            "code": 0,
            "data": {"message_id": f"om-{message_number}"},
        })

    notifier = FeishuNotifier(
        direct_settings(), transport=httpx.MockTransport(handler)
    )

    first_id = notifier.send_pending_inventory(
        "ou-dong", 2, "https://example.test/base"
    )
    second_id = notifier.send_pending_inventory(
        "ou-dong", 1, "https://example.test/base"
    )

    assert (first_id, second_id) == ("om-1", "om-2")
    auth_requests = [
        request for request in requests
        if request.url.path.endswith(
            "/auth/v3/tenant_access_token/internal"
        )
    ]
    message_requests = [
        request for request in requests
        if request.url.path.endswith("/im/v1/messages")
    ]
    assert len(auth_requests) == 1
    assert len(message_requests) == 2
    assert notifier._tenant_token_expires_at == 7240.0
    assert message_requests[0].url.params["receive_id_type"] == "open_id"
    assert message_requests[0].headers["Authorization"] == (
        "Bearer tenant-token"
    )
    body = json.loads(message_requests[0].content)
    assert body["receive_id"] == "ou-dong"
    assert body["msg_type"] == "interactive"
    content = json.loads(body["content"])
    assert content["header"]["template"] == "yellow"
    assert content["body"]["elements"][0]["content"].startswith(
        "## <font color='orange'>2</font>"
    )
    assert content["body"]["elements"][-1]["behaviors"][0][
        "default_url"
    ] == "https://example.test/base"


@pytest.mark.parametrize('base_synced', [False, True])
def test_task_failure_sends_red_card_with_error_summary(base_synced):
    requests = []
    settings = Settings(
        "https://example.test", 1536, "id", "secret",
        "https://example.test/hook",
    )
    transport = httpx.MockTransport(
        lambda request: requests.append(request)
        or httpx.Response(200, json={"code": 0})
    )

    from app.notifier import FeishuNotifier

    FeishuNotifier(
        settings, transport=transport
    ).send_task_failure("执行阶段失败：FeishuBaseError: schema mismatch", base_synced=base_synced)

    body = json.loads(requests[0].content)
    assert body["msg_type"] == "interactive"
    card = body["card"]
    assert card["header"]["template"] == "red"
    expected_stage = "多维表格已同步，后续通知流程未完成" if base_synced else "多维表格同步未完成"
    assert expected_stage in card["body"]["elements"][0]["content"]
    assert "FeishuBaseError" in card["body"]["elements"][1]["content"]


def test_all_interactive_cards_use_supported_header_icons():
    from app.notification_delivery import DeliveryReport
    from app.notifier import (
        build_department1_pending_card,
        build_department1_summary_card,
        build_inventory_summary_card,
        build_pending_inventory_card,
        build_task_failure_card,
    )

    report = DeliveryReport(1, 1, 1, 0, 0)
    cards_and_colors = [
        (
            build_inventory_summary_card(
                1, "https://example.test/base", report
            ),
            "blue",
        ),
        (
            build_pending_inventory_card(
                1, "https://example.test/base"
            ),
            "orange",
        ),
        (
            build_department1_pending_card(
                1, 1, "https://example.test/base"
            ),
            "orange",
        ),
        (
            build_department1_summary_card(
                1,
                1,
                "https://example.test/base",
                report,
            ),
            "blue",
        ),
        (build_task_failure_card("failed"), "red"),
    ]

    for card, color in cards_and_colors:
        assert card["header"]["icon"] == {
            "tag": "standard_icon",
            "token": "bell_outlined",
            "color": color,
        }


def test_cards_do_not_put_unsupported_corner_radius_on_columns():
    from app.notification_delivery import DeliveryReport
    from app.notifier import (
        build_inventory_summary_card,
        build_pending_inventory_card,
        build_task_failure_card,
    )

    cards = [
        build_inventory_summary_card(
            1,
            "https://example.test/base",
            DeliveryReport(1, 1, 1, 0, 0),
        ),
        build_pending_inventory_card(
            1, "https://example.test/base"
        ),
        build_task_failure_card("failed"),
    ]

    def walk(value):
        if isinstance(value, dict):
            yield value
            for item in value.values():
                yield from walk(item)
        elif isinstance(value, list):
            for item in value:
                yield from walk(item)

    columns = [
        item for card in cards for item in walk(card)
        if item.get("tag") == "column"
    ]
    assert columns
    assert all("corner_radius" not in item for item in columns)


def test_department1_cards_show_de_uk_and_total_counts():
    import json

    from app.notification_delivery import DeliveryReport
    from app.notifier import (
        build_department1_pending_card,
        build_department1_summary_card,
    )

    pending = json.dumps(
        build_department1_pending_card(
            2, 3, "https://example.test/base"
        ),
        ensure_ascii=False,
    )
    summary_card = build_department1_summary_card(
        7,
        11,
        "https://example.test/base",
        DeliveryReport(5, 4, 3, 1, 1),
    )
    summary = json.dumps(summary_card, ensure_ascii=False)

    assert all(
        value in pending
        for value in ["DE", "2", "UK", "3", "5"]
    )
    assert all(
        value in summary
        for value in ["DE", "7", "UK", "11", "18"]
    )
    metric_rows = [
        element["columns"]
        for element in summary_card["body"]["elements"]
        if element.get("tag") == "column_set"
    ]
    assert len(metric_rows) == 2
    assert [
        column["elements"][0]["content"] for column in metric_rows[1]
    ] == [
        "## 5",
        "## 4",
        "## <font color='green'>3</font>",
        "## <font color='red'>1</font>",
    ]
    assert [
        column["elements"][1]["content"] for column in metric_rows[1]
    ] == [
        "<font color='grey'>应通知运营</font>",
        "<font color='grey'>实际尝试</font>",
        "<font color='grey'>私聊成功</font>",
        "<font color='grey'>私聊失败</font>",
    ]


@pytest.mark.parametrize(
    ("failure_stage", "status", "code"),
    [
        ("auth", 403, 999),
        ("message", 400, 888),
    ],
)
def test_direct_message_failure_is_safe_but_keeps_status_and_code(
    failure_stage, status, code
):
    from app.notifier import FeishuNotifier, NotificationError

    def handler(request):
        if request.url.path.endswith(
            "/auth/v3/tenant_access_token/internal"
        ):
            if failure_stage == "auth":
                return httpx.Response(
                    403, json={"code": 999, "raw": "app-secret"}
                )
            return httpx.Response(200, json={
                "code": 0,
                "tenant_access_token": "tenant-secret-token",
                "expire": 7200,
            })
        return httpx.Response(
            400, json={"code": 888, "raw": "tenant-secret-token"}
        )

    notifier = FeishuNotifier(
        direct_settings(), transport=httpx.MockTransport(handler)
    )

    with pytest.raises(NotificationError) as error:
        notifier.send_pending_inventory(
            "ou-dong", 1, "https://example.test/base"
        )

    assert error.value.operation == (
        "authenticate" if failure_stage == "auth"
        else "send_direct_message"
    )
    assert error.value.http_status == status
    assert error.value.error_code == str(code)
    rendered = str(error.value)
    assert "app-secret" not in rendered
    assert "tenant-secret-token" not in rendered
    assert "ou-dong" not in rendered


def test_notification_error_properties_are_read_only():
    from app.notifier import NotificationError

    error = NotificationError(
        "safe",
        operation="send_direct_message",
        http_status=400,
        error_code="230013",
    )

    with pytest.raises(AttributeError):
        error.http_status = 500


@pytest.mark.parametrize(
    "data",
    [
        None,
        {},
        {"message_id": None},
        {"message_id": 123},
        {"message_id": ""},
        {"message_id": "   "},
    ],
)
def test_direct_message_requires_non_blank_message_id(data):
    from app.notifier import FeishuNotifier, NotificationError

    def handler(request):
        if request.url.path.endswith(
            "/auth/v3/tenant_access_token/internal"
        ):
            return httpx.Response(200, json={
                "code": 0,
                "tenant_access_token": "tenant-token",
                "expire": 7200,
            })
        return httpx.Response(200, json={"code": 0, "data": data})

    with pytest.raises(NotificationError) as error:
        FeishuNotifier(
            direct_settings(),
            transport=httpx.MockTransport(handler),
        ).send_pending_inventory(
            "ou-dong", 1, "https://example.test/base"
        )

    assert error.value.operation == "send_direct_message"
    assert error.value.http_status == 200
    assert "ou-dong" not in str(error.value)


@pytest.mark.parametrize("failure_stage", ["auth", "message"])
def test_direct_message_rejects_non_object_json_safely(failure_stage):
    from app.notifier import FeishuNotifier, NotificationError

    def handler(request):
        if request.url.path.endswith(
            "/auth/v3/tenant_access_token/internal"
        ):
            if failure_stage == "auth":
                return httpx.Response(200, json=["invalid"])
            return httpx.Response(200, json={
                "code": 0,
                "tenant_access_token": "tenant-token",
                "expire": 7200,
            })
        return httpx.Response(200, json=["invalid"])

    notifier = FeishuNotifier(
        direct_settings(), transport=httpx.MockTransport(handler)
    )

    with pytest.raises(NotificationError, match="rejected"):
        notifier.send_pending_inventory(
            "ou-dong", 1, "https://example.test/base"
        )


def test_resolved_issue_does_not_ask_operator_to_fix_data():
    from app.models import DataIssue, ProductKey
    from app.notifier import format_issue_message
    text = format_issue_message(DataIssue("RESOLVED", "异常已修复", ProductKey("A", "S")), "RESOLVE")
    assert "异常解除" in text
    assert "请运营核对计划表" not in text
def test_summary_cards_show_unassigned_records_without_private_recipients():
    import json
    from app.notification_delivery import DeliveryReport
    from app.notifier import build_inventory_summary_card, build_department1_summary_card

    report = DeliveryReport(0, 0, 0, 0, 0, unassigned_count=3)
    for card in [build_inventory_summary_card(3, "https://example.test", report),
                 build_department1_summary_card(1, 2, "https://example.test", report)]:
        content = json.dumps(card, ensure_ascii=False)
        assert "待分配负责人：3 条" in content
