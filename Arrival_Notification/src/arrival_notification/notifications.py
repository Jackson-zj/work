from __future__ import annotations

import logging
from collections import defaultdict

import requests

from .config import NotificationConfig
from .lark_cli import LarkCliError
from .models import BaseRecord, NotificationStats


logger = logging.getLogger(__name__)


def build_operator_card(count: int, base_url: str) -> dict:
    return {"schema":"2.0","config":{"width_mode":"compact"},
        "header":{"title":{"tag":"plain_text","content":"待处理到货提醒"},"template":"yellow"},
        "body":{"direction":"vertical","padding":"12px 12px 20px 12px","vertical_spacing":"12px","elements":[
            {"tag":"column_set","flex_mode":"none","columns":[{"tag":"column","width":"weighted","weight":1,
                "padding":"16px","elements":[{"tag":"markdown","content":f"# <font color='orange'>{count}</font>","text_align":"center"},
                    {"tag":"markdown","content":"<font color='grey'>条到货提醒待处理</font>","text_align":"center"}]}]},
            {"tag":"column_set","flex_mode":"none","columns":[{"tag":"column","width":"weighted","weight":1,
                "background_style":"yellow-50","padding":"12px","elements":[
                    {"tag":"markdown","content":"请核对到货订单，并在多维表格中更新处理状态与备注。"}]}]},
            {"tag":"button","text":{"tag":"plain_text","content":"立即处理"},"type":"primary_filled","width":"fill",
             "behaviors":[{"type":"open_url","default_url":base_url}]}
        ]}}


def notify_operators(records, mappings, base_url, sender, notification: NotificationConfig) -> NotificationStats:
    grouped = defaultdict(list)
    for row in records:
        if row.status == "待处理": grouped[row.operator].append(row)
    total_reminders = sum(len(rows) for rows in grouped.values())
    attempted = succeeded = failed = 0
    deliveries: list[tuple[str, int]] = []
    if notification.mode == "production":
        deliveries = [
            (open_id, len(rows))
            for operator, rows in grouped.items()
            if (open_id := mappings.get(operator))
        ]
    elif notification.mode == "test" and total_reminders:
        deliveries = [(open_id, total_reminders) for open_id in notification.test_open_ids]
    for open_id, count in deliveries:
        attempted += 1
        try:
            sender.send_private_card(open_id, build_operator_card(count, base_url)); succeeded += 1
        except LarkCliError as exc:
            failed += 1
            logger.warning(
                "运营私聊发送失败 recipient=***%s error=%s", open_id[-4:], exc
            )
    return NotificationStats(total_reminders, len(grouped), attempted, succeeded, failed, notification.mode)


def _metric(value: int, label: str, color: str | None = None) -> dict:
    number = str(value) if color is None else f"<font color='{color}'>{value}</font>"
    return {"tag":"column","width":"weighted","weight":1,"background_style":"grey-50","padding":"12px",
        "elements":[{"tag":"markdown","content":f"## {number}","text_align":"center"},
                    {"tag":"markdown","content":f"<font color='grey'>{label}</font>","text_align":"center"}]}


def build_group_card(stats: NotificationStats, base_url: str, status="success") -> dict:
    mode_label = {"production":"正式通知", "disabled":"仅更新表格", "test":"测试通知"}.get(stats.mode, stats.mode)
    return {"msg_type":"interactive","card":{"schema":"2.0","config":{"width_mode":"fill"},
        "header":{"title":{"tag":"plain_text","content":"到货提醒运行汇总"},
                  "template":"blue" if status=="success" else "red"},
        "body":{"direction":"vertical","padding":"12px","vertical_spacing":"12px","elements":[
            {"tag":"markdown","content":f"通知模式：{mode_label}"},
            {"tag":"column_set","flex_mode":"none","columns":[
                _metric(stats.total_reminders, "到货提醒总数"),
                _metric(stats.operators_due, "应通知运营"),
                _metric(stats.attempted, "实际尝试")]},
            {"tag":"column_set","flex_mode":"none","columns":[
                _metric(stats.succeeded, "私聊成功", "green"),
                _metric(stats.failed, "私聊失败", "red")]},
            {"tag":"button","text":{"tag":"plain_text","content":"查看到货提醒明细"},"type":"primary","width":"fill",
             "behaviors":[{"type":"open_url","default_url":base_url}]}
        ]}}}


def send_group_summary(url: str, payload: dict) -> None:
    response = requests.post(url, json=payload, timeout=(5, 15)); response.raise_for_status()
