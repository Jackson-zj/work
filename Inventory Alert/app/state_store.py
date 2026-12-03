from __future__ import annotations

import sqlite3
import json
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from app.models import ProductKey


@dataclass(frozen=True, slots=True)
class AlertEvent:
    alert_type: str
    key: ProductKey
    amount: Decimal | None
    fingerprint: str
    resolved: bool = False


@dataclass(frozen=True, slots=True)
class NotificationDecision:
    action: str


@dataclass(frozen=True, slots=True)
class SheetMetadata:
    spreadsheet_token: str
    sheet_id: str
    url: str
    data_rows: int
    cleanup_high_water: int = 0


@dataclass(frozen=True, slots=True)
class BaseMetadata:
    base_token: str
    table_id: str
    url: str
    field_ids: tuple[tuple[str, str], ...] = ()
    workflow_ids: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class NotificationDelivery:
    run_id: int
    operator_name: str
    operator_open_id: str
    pending_count: int
    status: str
    message_id: str | None = None
    http_status: int | None = None
    error_code: str | None = None
    attempted_at: str | None = None
    delivery_scope: str = "legacy"


class StateStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self._connect() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS alert_state (
                    alert_type TEXT NOT NULL,
                    asin TEXT NOT NULL,
                    client_sku TEXT NOT NULL,
                    amount TEXT,
                    fingerprint TEXT NOT NULL,
                    active INTEGER NOT NULL,
                    sent_at TEXT NOT NULL,
                    PRIMARY KEY (alert_type, asin, client_sku)
                );
                CREATE TABLE IF NOT EXISTS task_run (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    succeeded INTEGER,
                    summary TEXT
                );
                CREATE TABLE IF NOT EXISTS notification_delivery (
                    run_id INTEGER NOT NULL,
                    operator_name TEXT NOT NULL,
                    operator_open_id TEXT NOT NULL,
                    pending_count INTEGER NOT NULL CHECK (pending_count > 0),
                    status TEXT NOT NULL CHECK (
                        status IN (
                            'PLANNED',
                            'SENT',
                            'FAILED',
                            'SKIPPED_TEST_MODE'
                        )
                    ),
                    message_id TEXT,
                    http_status INTEGER,
                    error_code TEXT,
                    attempted_at TEXT,
                    delivery_scope TEXT NOT NULL DEFAULT 'legacy',
                    PRIMARY KEY (run_id, delivery_scope, operator_open_id),
                    FOREIGN KEY (run_id) REFERENCES task_run(id)
                );
                CREATE TABLE IF NOT EXISTS integration_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
            """)
            # Serialize schema inspection and migration across concurrent starters.
            connection.execute("BEGIN IMMEDIATE")
            columns = {
                row[1] for row in connection.execute(
                    "PRAGMA table_info(notification_delivery)"
                )
            }
            if "delivery_scope" not in columns:
                connection.execute("""
                    CREATE TABLE notification_delivery_scoped (
                        run_id INTEGER NOT NULL,
                        operator_name TEXT NOT NULL,
                        operator_open_id TEXT NOT NULL,
                        pending_count INTEGER NOT NULL CHECK (pending_count > 0),
                        status TEXT NOT NULL CHECK (status IN (
                            'PLANNED', 'SENT', 'FAILED', 'SKIPPED_TEST_MODE'
                        )),
                        message_id TEXT,
                        http_status INTEGER,
                        error_code TEXT,
                        attempted_at TEXT,
                        delivery_scope TEXT NOT NULL DEFAULT 'legacy',
                        PRIMARY KEY (run_id, delivery_scope, operator_open_id),
                        FOREIGN KEY (run_id) REFERENCES task_run(id)
                    )
                """)
                connection.execute("""
                    INSERT INTO notification_delivery_scoped
                    SELECT run_id, operator_name, operator_open_id,
                           pending_count, status, message_id,
                           http_status, error_code, attempted_at, 'legacy'
                    FROM notification_delivery
                """)
                connection.execute("DROP TABLE notification_delivery")
                connection.execute(
                    "ALTER TABLE notification_delivery_scoped RENAME TO notification_delivery"
                )

    def decide(self, event: AlertEvent) -> NotificationDecision:
        row = self._load(event)
        if event.resolved:
            return NotificationDecision("RESOLVE" if row and row[2] else "SUPPRESS")
        if not row or not row[2]:
            return NotificationDecision("OPEN")
        old_amount = Decimal(row[0]) if row[0] is not None else None
        old_fingerprint = row[1]
        if event.alert_type == "SHORTAGE":
            action = "UPDATE" if event.amount is not None and old_amount is not None and event.amount > old_amount else "SUPPRESS"
        else:
            action = "UPDATE" if event.fingerprint != old_fingerprint else "SUPPRESS"
        return NotificationDecision(action)

    def mark_sent(self, event: AlertEvent, sent_at: datetime) -> None:
        with self._connect() as connection:
            connection.execute("""
                INSERT INTO alert_state(alert_type, asin, client_sku, amount, fingerprint, active, sent_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(alert_type, asin, client_sku) DO UPDATE SET
                    amount=excluded.amount, fingerprint=excluded.fingerprint,
                    active=excluded.active, sent_at=excluded.sent_at
            """, (
                event.alert_type, event.key.asin, event.key.client_sku,
                str(event.amount) if event.amount is not None else None,
                event.fingerprint, 0 if event.resolved else 1, sent_at.isoformat(),
            ))

    def active_keys(self, alert_type: str) -> set[ProductKey]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT asin, client_sku FROM alert_state WHERE alert_type=? AND active=1",
                (alert_type,),
            ).fetchall()
        return {ProductKey(*row) for row in rows}

    def get_sheet_metadata(self) -> SheetMetadata | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT value FROM integration_state WHERE key=?",
                ("feishu_inventory_sheet",),
            ).fetchone()
        if row is None:
            return None
        value = json.loads(row[0])
        return SheetMetadata(
            value["spreadsheet_token"], value["sheet_id"],
            value["url"], int(value["data_rows"]),
            int(value.get("cleanup_high_water", 0)),
        )

    def save_sheet_metadata(self, metadata: SheetMetadata) -> None:
        value = json.dumps({
            "spreadsheet_token": metadata.spreadsheet_token,
            "sheet_id": metadata.sheet_id,
            "url": metadata.url,
            "data_rows": metadata.data_rows,
            "cleanup_high_water": metadata.cleanup_high_water,
        }, ensure_ascii=False, sort_keys=True)
        with self._connect() as connection:
            connection.execute("""
                INSERT INTO integration_state(key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value
            """, ("feishu_inventory_sheet", value))

    def get_base_metadata(
        self, dataset_id: str | None = None
    ) -> BaseMetadata | None:
        key = (
            "feishu_inventory_base"
            if dataset_id is None
            else f"feishu_inventory_base:{dataset_id}"
        )
        with self._connect() as connection:
            row = connection.execute(
                "SELECT value FROM integration_state WHERE key=?",
                (key,),
            ).fetchone()
        if row is None:
            return None
        value = json.loads(row[0])
        return BaseMetadata(
            value["base_token"],
            value["table_id"],
            value["url"],
            tuple(
                (str(key), str(item))
                for key, item in value.get("field_ids", [])
            ),
            tuple(
                (str(key), str(item))
                for key, item in value.get("workflow_ids", [])
            ),
        )

    def save_base_metadata(
        self,
        metadata: BaseMetadata,
        dataset_id: str | None = None,
    ) -> None:
        key = (
            "feishu_inventory_base"
            if dataset_id is None
            else f"feishu_inventory_base:{dataset_id}"
        )
        value = json.dumps({
            "base_token": metadata.base_token,
            "table_id": metadata.table_id,
            "url": metadata.url,
            "field_ids": list(metadata.field_ids),
            "workflow_ids": list(metadata.workflow_ids),
        }, ensure_ascii=False, sort_keys=True)
        with self._connect() as connection:
            connection.execute("""
                INSERT INTO integration_state(key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value
            """, (key, value))

    def start_run(self, started_at: datetime) -> int:
        with self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO task_run(started_at) VALUES (?)", (started_at.isoformat(),)
            )
            return int(cursor.lastrowid)

    def finish_run(
        self, run_id: int, finished_at: datetime, succeeded: bool, summary: dict
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE task_run SET finished_at=?, succeeded=?, summary=? WHERE id=?",
                (finished_at.isoformat(), int(succeeded), json.dumps(summary, ensure_ascii=False, sort_keys=True), run_id),
            )

    def get_run(self, run_id: int) -> dict:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT started_at, finished_at, succeeded, summary FROM task_run WHERE id=?",
                (run_id,),
            ).fetchone()
        if row is None:
            raise KeyError(run_id)
        return {
            "started_at": row[0], "finished_at": row[1], "succeeded": bool(row[2]),
            "summary": json.loads(row[3] or "{}"),
        }

    def create_notification_deliveries(
        self, deliveries: tuple[NotificationDelivery, ...]
    ) -> None:
        with self._connect() as connection:
            connection.executemany("""
                INSERT INTO notification_delivery(
                    run_id, operator_name, operator_open_id,
                    pending_count, status, message_id,
                    http_status, error_code, attempted_at, delivery_scope
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                (
                    item.run_id,
                    item.operator_name,
                    item.operator_open_id,
                    item.pending_count,
                    item.status,
                    item.message_id,
                    item.http_status,
                    item.error_code,
                    item.attempted_at,
                    item.delivery_scope,
                )
                for item in deliveries
            ))

    def mark_notification_sent(
        self,
        run_id: int,
        operator_open_id: str,
        message_id: str,
        attempted_at: datetime,
        *,
        delivery_scope: str = "legacy",
    ) -> None:
        if not message_id.strip():
            raise ValueError("message_id must not be blank")
        with self._connect() as connection:
            cursor = connection.execute("""
                UPDATE notification_delivery
                SET status='SENT', message_id=?, http_status=NULL,
                    error_code=NULL, attempted_at=?
                WHERE run_id=? AND operator_open_id=? AND delivery_scope=? AND status='PLANNED'
            """, (
                message_id,
                attempted_at.isoformat(),
                run_id,
                operator_open_id,
                delivery_scope,
            ))
            if cursor.rowcount != 1:
                raise RuntimeError(
                    "notification delivery is not PLANNED"
                )

    def mark_notification_failed(
        self,
        run_id: int,
        operator_open_id: str,
        http_status: int | None,
        error_code: str | None,
        attempted_at: datetime,
        *,
        delivery_scope: str = "legacy",
    ) -> None:
        with self._connect() as connection:
            cursor = connection.execute("""
                UPDATE notification_delivery
                SET status='FAILED', message_id=NULL, http_status=?,
                    error_code=?, attempted_at=?
                WHERE run_id=? AND operator_open_id=? AND delivery_scope=? AND status='PLANNED'
            """, (
                http_status,
                error_code,
                attempted_at.isoformat(),
                run_id,
                operator_open_id,
                delivery_scope,
            ))
            if cursor.rowcount != 1:
                raise RuntimeError(
                    "notification delivery is not PLANNED"
                )

    def get_notification_deliveries(
        self, run_id: int
    ) -> tuple[NotificationDelivery, ...]:
        with self._connect() as connection:
            rows = connection.execute("""
                SELECT run_id, operator_name, operator_open_id,
                       pending_count, status, message_id,
                       http_status, error_code, attempted_at, delivery_scope
                FROM notification_delivery
                WHERE run_id=?
                ORDER BY operator_open_id, delivery_scope
            """, (run_id,)).fetchall()
        return tuple(NotificationDelivery(*row) for row in rows)

    def _load(self, event: AlertEvent):
        with self._connect() as connection:
            return connection.execute(
                "SELECT amount, fingerprint, active FROM alert_state WHERE alert_type=? AND asin=? AND client_sku=?",
                (event.alert_type, event.key.asin, event.key.client_sku),
            ).fetchone()

    def _connect(self):
        connection = sqlite3.connect(self.path)
        connection.execute("PRAGMA foreign_keys = ON")
        return connection
