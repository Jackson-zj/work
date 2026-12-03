from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from app.state_store import NotificationDelivery


class NotificationAuditNotFound(LookupError):
    pass


@dataclass(frozen=True, slots=True)
class NotificationAudit:
    run_id: int
    started_at: str
    deliveries: tuple[NotificationDelivery, ...]


def _readonly_uri(path: Path) -> str:
    return f"{path.resolve().as_uri()}?mode=ro"


def load_notification_audit(
    path: Path, run_id: int | None = None
) -> NotificationAudit:
    with sqlite3.connect(
        _readonly_uri(path), uri=True
    ) as connection:
        if run_id is None:
            row = connection.execute(
                "SELECT MAX(run_id) FROM notification_delivery"
            ).fetchone()
            run_id = row[0] if row else None
        if run_id is None:
            raise NotificationAuditNotFound(
                "未找到通知投递审计记录"
            )
        run = connection.execute(
            "SELECT started_at FROM task_run WHERE id=?",
            (run_id,),
        ).fetchone()
        columns = {row[1] for row in connection.execute(
            "PRAGMA table_info(notification_delivery)"
        )}
        scope_column = "delivery_scope" if "delivery_scope" in columns else "'legacy'"
        rows = connection.execute(f"""
            SELECT run_id, operator_name, operator_open_id,
                   pending_count, status, message_id,
                   http_status, error_code, attempted_at, {scope_column} AS delivery_scope
            FROM notification_delivery
            WHERE run_id=?
            ORDER BY CASE status
                WHEN 'FAILED' THEN 0
                WHEN 'PLANNED' THEN 1
                WHEN 'SENT' THEN 2
                ELSE 3
            END, operator_name, operator_open_id, delivery_scope
        """, (run_id,)).fetchall()
    if run is None or not rows:
        raise NotificationAuditNotFound(
            f"运行 {run_id} 没有通知投递审计记录"
        )
    return NotificationAudit(
        int(run_id),
        str(run[0]),
        tuple(NotificationDelivery(*row) for row in rows),
    )


def format_notification_audit(
    audit: NotificationAudit,
) -> str:
    rows = []
    for item in audit.deliveries:
        status = (
            "结果未知"
            if item.status == "PLANNED"
            else item.status
        )
        rows.append((
            item.operator_name,
            {
                "legacy": "历史/单部门",
                "department2": "二部",
                "department1": "一部",
                "tail_takeover": "尾部接管",
            }.get(item.delivery_scope, item.delivery_scope),
            str(item.pending_count),
            status,
            "" if item.http_status is None
            else str(item.http_status),
            item.error_code or "",
            item.message_id or "",
        ))
    headers = (
        "运营",
        "通知范围",
        "待处理数",
        "状态",
        "HTTP",
        "错误码",
        "Message ID",
    )
    widths = [
        max(
            len(headers[index]),
            *(len(row[index]) for row in rows),
        )
        for index in range(len(headers))
    ]

    def render(row):
        return "  ".join(
            value.ljust(widths[index])
            for index, value in enumerate(row)
        ).rstrip()

    return "\n".join([
        f"运行 ID：{audit.run_id}",
        f"开始时间：{audit.started_at}",
        "",
        render(headers),
        *(render(row) for row in rows),
    ])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="查询库存预警私聊投递审计"
    )
    parser.add_argument("--run-id", type=int)
    args = parser.parse_args(argv)
    load_dotenv()
    raw_path = os.getenv("STATE_DB_PATH", "").strip()
    if not raw_path:
        print("STATE_DB_PATH 未配置", file=sys.stderr)
        return 2
    try:
        audit = load_notification_audit(
            Path(raw_path), args.run_id
        )
    except (
        NotificationAuditNotFound,
        sqlite3.Error,
        OSError,
    ) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(format_notification_audit(audit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
