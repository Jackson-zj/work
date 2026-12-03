from __future__ import annotations

from decimal import Decimal
from collections.abc import Callable
import json
import time
from typing import TYPE_CHECKING

import httpx

from app.config import Settings
from app.http_retry import RetryExhausted, RetryPolicy, execute_with_retry
from app.models import DataIssue, InventoryEvaluation

if TYPE_CHECKING:
    from app.notification_delivery import DeliveryReport


class NotificationError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        operation: str,
        http_status: int | None = None,
        error_code: str | None = None,
    ):
        super().__init__(message)
        self._operation = operation
        self._http_status = http_status
        self._error_code = error_code

    @property
    def operation(self) -> str:
        return self._operation

    @property
    def http_status(self) -> int | None:
        return self._http_status

    @property
    def error_code(self) -> str | None:
        return self._error_code


def format_quantity(value: Decimal) -> str:
    if value == value.to_integral():
        return f"{int(value):,}"
    return f"{value:,.8f}".rstrip("0").rstrip(".")


def format_pending_inventory_message(count: int, url: str) -> str:
    if count <= 0:
        raise ValueError("pending count must be positive")
    return (
        f"你有 {count} 条待处理的库存预警，请及时处理：\n"
        f"{url}"
    )


def _open_url_button(text: str, url: str) -> dict:
    return {
        "tag": "button",
        "text": {"tag": "plain_text", "content": text},
        "type": "primary",
        "width": "fill",
        "behaviors": [{
            "type": "open_url",
            "default_url": url,
        }],
    }


def _header_icon(color: str) -> dict:
    return {
        "tag": "standard_icon",
        "token": "bell_outlined",
        "color": color,
    }


def _metric_column(value: int, label: str, color: str | None = None) -> dict:
    rendered = str(value)
    if color:
        rendered = f"<font color='{color}'>{rendered}</font>"
    return {
        "tag": "column",
        "width": "weighted",
        "weight": 1,
        "background_style": "grey-50",
        "padding": "10px 6px 10px 6px",
        "vertical_spacing": "2px",
        "elements": [
            {
                "tag": "markdown",
                "content": f"## {rendered}",
                "text_align": "center",
            },
            {
                "tag": "markdown",
                "content": f"<font color='grey'>{label}</font>",
                "text_align": "center",
                "text_size": "notation",
            },
        ],
    }


def build_inventory_summary_card(
    shortage_count: int,
    url: str,
    report: "DeliveryReport",
) -> dict:
    elements: list[dict] = [{
        "tag": "column_set",
        "flex_mode": "none",
        "horizontal_spacing": "8px",
        "columns": [
            _metric_column(shortage_count, "当前预警"),
            _metric_column(report.expected, "应通知运营"),
            _metric_column(report.attempted, "实际尝试"),
            _metric_column(report.sent, "私聊成功", "green"),
            _metric_column(report.failed, "私聊失败", "red"),
        ],
    }]
    elements.append({
        "tag": "markdown",
        "content": f"待分配负责人：{report.unassigned_count} 条",
    })
    if report.skipped:
        elements.append({
            "tag": "markdown",
            "content": (
                f"<font color='grey'>测试模式跳过："
                f"{report.skipped} 人</font>"
            ),
            "text_size": "notation",
        })
    if report.failures:
        failure_lines = "\n".join(
            f"- {item.operator_name}："
            f"{item.http_status or ''}"
            f"{' / ' if item.http_status and item.error_code else ''}"
            f"{item.error_code or '发送失败'}"
            for item in report.failures[:20]
        )
        elements.append({
            "tag": "markdown",
            "content": f"**失败明细**\n{failure_lines}",
        })
    elements.append(_open_url_button("查看库存预警明细", url))
    return {
        "schema": "2.0",
        "config": {
            "update_multi": True,
            "width_mode": "default",
            "summary": {"content": f"当前库存预警：{shortage_count} 条"},
        },
        "header": {
            "title": {
                "tag": "plain_text",
                "content": "二部库存预警日报",
            },
            "template": "blue",
            "icon": _header_icon("blue"),
        },
        "body": {
            "direction": "vertical",
            "vertical_spacing": "12px",
            "padding": "12px 12px 16px 12px",
            "elements": elements,
        },
    }


def build_pending_inventory_card(count: int, url: str) -> dict:
    if count <= 0:
        raise ValueError("pending count must be positive")
    return {
        "schema": "2.0",
        "config": {
            "update_multi": True,
            "width_mode": "compact",
            "summary": {"content": f"你有 {count} 条库存预警待处理"},
        },
        "header": {
            "title": {
                "tag": "plain_text",
                "content": "待处理库存预警",
            },
            "template": "yellow",
            "icon": _header_icon("orange"),
        },
        "body": {
            "direction": "vertical",
            "vertical_spacing": "12px",
            "padding": "12px 12px 16px 12px",
            "elements": [
                {
                    "tag": "markdown",
                    "content": (
                        f"## <font color='orange'>{count}</font>\n"
                        "<font color='grey'>条库存预警待处理</font>"
                    ),
                },
                {
                    "tag": "column_set",
                    "flex_mode": "none",
                    "columns": [{
                        "tag": "column",
                        "width": "weighted",
                        "weight": 1,
                        "background_style": "yellow-50",
                        "padding": "10px 12px 10px 12px",
                        "elements": [{
                            "tag": "markdown",
                            "content": (
                                "请核对库存缺口，并在多维表格中"
                                "更新处理状态与备注。"
                            ),
                        }],
                    }],
                },
                _open_url_button("立即处理", url),
            ],
        },
    }


def build_tail_takeover_pending_card(
    department2_count: int,
    de_count: int,
    uk_count: int,
    url: str,
) -> dict:
    total = department2_count + de_count + uk_count
    if total <= 0:
        raise ValueError("pending count must be positive")
    return {
        "schema": "2.0",
        "config": {
            "update_multi": True,
            "width_mode": "compact",
            "summary": {"content": f"你有 {total} 条库存预警待处理"},
        },
        "header": {
            "title": {
                "tag": "plain_text",
                "content": "待处理库存预警",
            },
            "template": "yellow",
            "icon": _header_icon("orange"),
        },
        "body": {
            "direction": "vertical",
            "vertical_spacing": "12px",
            "padding": "12px 12px 16px 12px",
            "elements": [
                {
                    "tag": "markdown",
                    "content": (
                        f"## <font color='orange'>{total}</font>\n"
                        "<font color='grey'>条库存预警待处理</font>"
                    ),
                },
                {
                    "tag": "column_set",
                    "columns": [
                        _metric_column(department2_count, "二部"),
                        _metric_column(de_count, "一部 DE"),
                        _metric_column(uk_count, "一部 UK"),
                    ],
                },
                {
                    "tag": "column_set",
                    "flex_mode": "none",
                    "columns": [{
                        "tag": "column",
                        "width": "weighted",
                        "weight": 1,
                        "background_style": "yellow-50",
                        "padding": "10px 12px 10px 12px",
                        "elements": [{
                            "tag": "markdown",
                            "content": (
                                "请核对库存缺口，并在多维表格中"
                                "更新处理状态与备注。"
                            ),
                        }],
                    }],
                },
                _open_url_button("立即处理", url),
            ],
        },
    }


def build_department1_pending_card(
    de_count: int, uk_count: int, url: str
) -> dict:
    total = de_count + uk_count
    if total <= 0:
        raise ValueError("pending count must be positive")
    return {
        "schema": "2.0",
        "config": {
            "update_multi": True,
            "width_mode": "compact",
            "summary": {
                "content": (
                    f"一部库存预警待处理：DE {de_count}，"
                    f"UK {uk_count}，合计 {total}"
                )
            },
        },
        "header": {
            "title": {
                "tag": "plain_text",
                "content": "一部待处理库存预警",
            },
            "template": "yellow",
            "icon": _header_icon("orange"),
        },
        "body": {
            "direction": "vertical",
            "elements": [
                {
                    "tag": "column_set",
                    "columns": [
                        _metric_column(de_count, "DE"),
                        _metric_column(uk_count, "UK"),
                        _metric_column(total, "合计", "orange"),
                    ],
                },
                _open_url_button("立即处理", url),
            ],
        },
    }


def build_department1_summary_card(
    de_count: int,
    uk_count: int,
    url: str,
    report: "DeliveryReport",
) -> dict:
    total = de_count + uk_count
    return {
        "schema": "2.0",
        "config": {
            "update_multi": True,
            "summary": {
                "content": (
                    f"一部库存预警：DE {de_count}，"
                    f"UK {uk_count}，合计 {total}"
                )
            },
        },
        "header": {
            "title": {
                "tag": "plain_text",
                "content": "一部库存预警日报",
            },
            "template": "blue",
            "icon": _header_icon("blue"),
        },
        "body": {
            "direction": "vertical",
            "elements": [
                {
                    "tag": "column_set",
                    "columns": [
                        _metric_column(de_count, "DE"),
                        _metric_column(uk_count, "UK"),
                        _metric_column(total, "合计"),
                    ],
                },
                {
                    "tag": "column_set",
                    "columns": [
                        _metric_column(report.expected, "应通知运营"),
                        _metric_column(report.attempted, "实际尝试"),
                        _metric_column(
                            report.sent, "私聊成功", "green"
                        ),
                        _metric_column(
                            report.failed, "私聊失败", "red"
                        ),
                    ],
                },
                {
                    "tag": "markdown",
                    "content": f"待分配负责人：{report.unassigned_count} 条",
                },
                _open_url_button("查看库存预警明细", url),
            ],
        },
    }


def build_task_failure_card(message: str, *, base_synced: bool = False) -> dict:
    safe_message = (
        message.replace("&", "&#38;")
        .replace("<", "&#60;")
        .replace(">", "&#62;")
    )
    return {
        "schema": "2.0",
        "config": {
            "update_multi": True,
            "width_mode": "compact",
            "summary": {"content": "库存预警任务失败"},
        },
        "header": {
            "title": {
                "tag": "plain_text",
                "content": "库存预警任务失败",
            },
            "template": "red",
            "icon": _header_icon("red"),
        },
        "body": {
            "direction": "vertical",
            "vertical_spacing": "12px",
            "padding": "12px 12px 16px 12px",
            "elements": [
                {
                    "tag": "markdown",
                    "content": (
                        "**多维表格已同步，后续通知流程未完成**"
                        if base_synced else "**多维表格同步未完成**"
                    ),
                },
                {
                    "tag": "markdown",
                    "content": safe_message,
                },
                {
                    "tag": "column_set",
                    "flex_mode": "none",
                    "columns": [{
                        "tag": "column",
                        "width": "weighted",
                        "weight": 1,
                        "background_style": "red-50",
                        "padding": "10px 12px 10px 12px",
                        "elements": [{
                            "tag": "markdown",
                            "content": (
                                "请根据错误摘要检查配置或接口状态。"
                            ),
                        }],
                    }],
                },
            ],
        },
    }


def format_inventory_message(value: InventoryEvaluation, action: str) -> str:
    title = "库存预警解除" if action == "RESOLVE" else "库存不足预警"
    return "\n".join([
        f"【{title}】", "", f"商品：{value.plan.product_name}",
        f"ASIN：{value.plan.key.asin}", f"自定义SKU：{value.listing.key.client_sku}",
        f"运营：{value.plan.operator}", "",
        f"当前月计划：{value.current_month}，{format_quantity(value.current_target)}",
        f"下月计划：{value.next_month}，{format_quantity(value.next_target)}",
        f"下下月计划：{value.following_month}，{format_quantity(value.following_target)}",
        f"三月计划合计：{format_quantity(value.required_stock)}", "",
        f"可用库存：{format_quantity(value.listing.available_inventory)}",
        f"在途数量：{format_quantity(value.in_transit_stock)}",
        f"可支撑库存：{format_quantity(value.support_stock)}", "",
        f"预计缺口：{format_quantity(value.shortage)}",
        "预计断货日期：" + (
            value.estimated_stockout_date.isoformat()
            if value.estimated_stockout_date is not None
            else "暂无"
        ),
        "建议：请确认并安排补货。" if action != "RESOLVE" else "状态：库存已恢复充足。",
    ])


def format_issue_message(issue: DataIssue, action: str) -> str:
    title = "数据异常解除" if action == "RESOLVE" else "计划数据异常"
    key = issue.key
    lines = [f"【库存预警任务｜{title}】", "", f"异常：{issue.message}"]
    if key:
        lines.extend([f"ASIN：{key.asin}", f"自定义SKU：{key.client_sku}"])
    if issue.source_rows:
        lines.append("来源行：" + ", ".join(map(str, issue.source_rows)))
    if issue.details:
        lines.append(f"详情：{dict(issue.details)}")
    lines.append(
        "状态：数据异常已解除。"
        if action == "RESOLVE"
        else "处理结果：已跳过库存预警计算，请运营核对计划表。"
    )
    return "\n".join(lines)


class FeishuNotifier:
    _BASE_URL = "https://open.feishu.cn/open-apis"

    def __init__(
        self,
        settings: Settings,
        transport: httpx.BaseTransport | None = None,
        retry_sleep: Callable[[float], None] = time.sleep,
    ):
        self._webhook = settings.feishu_webhook_url
        self._app_id = settings.feishu_app_id
        self._app_secret = settings.feishu_app_secret
        self._client = httpx.Client(transport=transport, timeout=15)
        self._tenant_token: str | None = None
        self._tenant_token_expires_at = 0.0
        self._retry_sleep = retry_sleep

    def send_text(self, message: str) -> None:
        self._send_webhook_payload({
            "msg_type": "text",
            "content": {"text": message},
        })

    def send_card(self, card: dict) -> None:
        self._send_webhook_payload({
            "msg_type": "interactive",
            "card": card,
        })

    def _send_webhook_payload(self, body: dict) -> None:
        try:
            response = execute_with_retry(
                lambda: self._client.post(self._webhook, json=body),
                policy=RetryPolicy(idempotent=False),
                service="feishu",
                operation_name="group_webhook",
                sleep=self._retry_sleep,
            )
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPStatusError as exc:
            raise NotificationError(
                "Feishu webhook returned an invalid response",
                operation="send_group_webhook",
                http_status=exc.response.status_code,
            ) from None
        except (httpx.HTTPError, RetryExhausted, ValueError):
            raise NotificationError(
                "Feishu webhook returned an invalid response",
                operation="send_group_webhook",
            ) from None
        if not isinstance(payload, dict):
            raise NotificationError(
                "Feishu webhook returned an invalid response",
                operation="send_group_webhook",
                http_status=response.status_code,
            )
        code = payload.get("StatusCode", payload.get("code"))
        if code != 0:
            raise NotificationError(
                "Feishu webhook rejected the message",
                operation="send_group_webhook",
                http_status=response.status_code,
                error_code=None if code is None else str(code),
            )

    def send_inventory(self, value: InventoryEvaluation, action: str) -> None:
        self.send_text(format_inventory_message(value, action))

    def send_inventory_summary(
        self,
        count: int,
        url: str,
        report: "DeliveryReport",
    ) -> None:
        self.send_card(build_inventory_summary_card(count, url, report))

    def _get_tenant_token(self) -> str:
        now = time.monotonic()
        if self._tenant_token and now < self._tenant_token_expires_at:
            return self._tenant_token
        try:
            response = execute_with_retry(
                self._request_token,
                policy=RetryPolicy(idempotent=True),
                service="feishu",
                operation_name="notifier_token",
                sleep=self._retry_sleep,
            )
            payload = response.json()
            code = (
                payload.get("code", "unknown")
                if isinstance(payload, dict)
                else "unknown"
            )
            if (
                not response.is_success
                or not isinstance(payload, dict)
                or code != 0
            ):
                raise NotificationError(
                    "Feishu authentication was rejected "
                    f"(HTTP {response.status_code}, "
                    f"code {code})",
                    operation="authenticate",
                    http_status=response.status_code,
                    error_code=(
                        None if code == "unknown" else str(code)
                    ),
                )
            token = str(payload["tenant_access_token"])
            expires_in = int(payload.get("expire", 7200))
        except NotificationError:
            raise
        except (
            httpx.HTTPError,
            RetryExhausted,
            ValueError,
            KeyError,
            TypeError,
        ):
            raise NotificationError(
                "Feishu authentication failed",
                operation="authenticate",
            ) from None
        self._tenant_token = token
        self._tenant_token_expires_at = (
            now + max(0, expires_in - 60)
        )
        return token

    def _request_token(self) -> httpx.Response:
        response = self._client.post(
            f"{self._BASE_URL}/auth/v3/tenant_access_token/internal",
            json={
                "app_id": self._app_id,
                "app_secret": self._app_secret,
            },
        )
        if response.status_code in {408, 429, 500, 502, 503, 504}:
            response.raise_for_status()
        return response

    def send_pending_inventory(
        self, open_id: str, count: int, url: str
    ) -> str:
        return self._send_application_card(
            open_id, build_pending_inventory_card(count, url)
        )

    def send_department1_pending(
        self,
        open_id: str,
        de_count: int,
        uk_count: int,
        url: str,
    ) -> str:
        return self._send_application_card(
            open_id,
            build_department1_pending_card(
                de_count, uk_count, url
            ),
        )

    def send_tail_takeover_pending(
        self,
        open_id: str,
        department2_count: int,
        de_count: int,
        uk_count: int,
        url: str,
    ) -> str:
        return self._send_application_card(
            open_id,
            build_tail_takeover_pending_card(
                department2_count,
                de_count,
                uk_count,
                url,
            ),
        )

    def send_department1_summary(
        self,
        de_count: int,
        uk_count: int,
        url: str,
        report: "DeliveryReport",
    ) -> None:
        self.send_card(
            build_department1_summary_card(
                de_count, uk_count, url, report
            )
        )

    def _send_application_card(
        self, open_id: str, card: dict
    ) -> str:
        try:
            response = execute_with_retry(
                lambda: self._client.post(
                    f"{self._BASE_URL}/im/v1/messages",
                    params={"receive_id_type": "open_id"},
                    headers={
                        "Authorization": (
                            f"Bearer {self._get_tenant_token()}"
                        )
                    },
                    json={
                        "receive_id": open_id,
                        "msg_type": "interactive",
                        "content": json.dumps(card, ensure_ascii=False),
                    },
                ),
                policy=RetryPolicy(idempotent=False),
                service="feishu",
                operation_name="direct_message",
                sleep=self._retry_sleep,
            )
            payload = response.json()
            code = (
                payload.get("code", "unknown")
                if isinstance(payload, dict)
                else "unknown"
            )
        except NotificationError:
            raise
        except (httpx.HTTPError, RetryExhausted, ValueError):
            raise NotificationError(
                "Feishu direct message failed",
                operation="send_direct_message",
            ) from None
        if (
            not response.is_success
            or not isinstance(payload, dict)
            or code != 0
        ):
            raise NotificationError(
                "Feishu direct message was rejected "
                f"(HTTP {response.status_code}, "
                f"code {code})",
                operation="send_direct_message",
                http_status=response.status_code,
                error_code=(
                    None if code == "unknown" else str(code)
                ),
            )
        data = payload.get("data")
        message_id = (
            data.get("message_id")
            if isinstance(data, dict)
            else None
        )
        if (
            not isinstance(message_id, str)
            or not message_id.strip()
        ):
            raise NotificationError(
                "Feishu direct message returned no message evidence",
                operation="send_direct_message",
                http_status=response.status_code,
                error_code=str(code),
            )
        return message_id.strip()

    def send_issue(self, issue: DataIssue, action: str) -> None:
        self.send_text(format_issue_message(issue, action))

    def send_task_failure(self, message: str, *, base_synced: bool = False) -> None:
        self.send_card(build_task_failure_card(message, base_synced=base_synced))
