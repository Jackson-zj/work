from __future__ import annotations

import sqlite3
from datetime import date, datetime
from pathlib import Path


ORDERS_SCHEMA = """
CREATE TABLE orders (
  order_code TEXT PRIMARY KEY,
  status TEXT NOT NULL CHECK(status IN ('pending','completed','voided')),
  discovered_at TEXT NOT NULL,
  source_add_time TEXT,
  source_update_time TEXT,
  completed_at TEXT,
  last_checked_at TEXT,
  last_error TEXT,
  operator TEXT
)
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
  order_code TEXT PRIMARY KEY,
  status TEXT NOT NULL CHECK(status IN ('pending','completed','voided')),
  discovered_at TEXT NOT NULL,
  source_add_time TEXT,
  source_update_time TEXT,
  completed_at TEXT,
  last_checked_at TEXT,
  last_error TEXT,
  operator TEXT
);
CREATE TABLE IF NOT EXISTS sync_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS feishu_resource (
  singleton INTEGER PRIMARY KEY CHECK(singleton=1),
  app_token TEXT NOT NULL, table_id TEXT NOT NULL, base_url TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS job_runs (
  id INTEGER PRIMARY KEY,
  started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL,
  discovered_orders INTEGER NOT NULL DEFAULT 0,
  pending_orders INTEGER NOT NULL DEFAULT 0,
  ready_orders INTEGER NOT NULL DEFAULT 0,
  operators_due INTEGER NOT NULL DEFAULT 0,
  dm_attempted INTEGER NOT NULL DEFAULT 0,
  dm_succeeded INTEGER NOT NULL DEFAULT 0,
  dm_failed INTEGER NOT NULL DEFAULT 0,
  error_summary TEXT
);
"""


class Repository:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")

    def initialize(self) -> None:
        with self.connection:
            self.connection.executescript(SCHEMA)
        self._migrate_orders_status()

    def _migrate_orders_status(self) -> None:
        row = self.connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='orders'"
        ).fetchone()
        if row is None:
            return
        columns = {
            item["name"] for item in self.connection.execute("PRAGMA table_info(orders)")
        }
        if "'voided'" in str(row["sql"]):
            if "operator" not in columns:
                with self.connection:
                    self.connection.execute("ALTER TABLE orders ADD COLUMN operator TEXT")
            return
        with self.connection:
            self.connection.execute("ALTER TABLE orders RENAME TO orders_legacy")
            self.connection.execute(ORDERS_SCHEMA)
            self.connection.execute(
                "INSERT INTO orders("
                "order_code,status,discovered_at,source_add_time,source_update_time,"
                "completed_at,last_checked_at,last_error"
                ") SELECT order_code,status,discovered_at,source_add_time,source_update_time,"
                "completed_at,last_checked_at,last_error FROM orders_legacy"
            )
            self.connection.execute("DROP TABLE orders_legacy")

    def upsert_pending_orders(self, codes: list[str], discovered_at: datetime) -> None:
        rows = [(str(code), discovered_at.isoformat()) for code in dict.fromkeys(codes)]
        with self.connection:
            self.connection.executemany(
                "INSERT OR IGNORE INTO orders(order_code,status,discovered_at) VALUES(?,'pending',?)", rows
            )

    def pending_order_codes(self) -> list[str]:
        rows = self.connection.execute(
            "SELECT order_code FROM orders WHERE status='pending' ORDER BY order_code"
        ).fetchall()
        return [row["order_code"] for row in rows]

    def initialize_pending_operators(
        self, operators: dict[str, str], excluded_codes: list[str]
    ) -> tuple[int, int]:
        update_rows = [(operator, str(code)) for code, operator in operators.items()]
        delete_rows = [(str(code),) for code in dict.fromkeys(excluded_codes)]
        with self.connection:
            updated = self.connection.executemany(
                "UPDATE orders SET operator=? WHERE order_code=? AND status='pending'",
                update_rows,
            ).rowcount
            deleted = self.connection.executemany(
                "DELETE FROM orders WHERE order_code=? AND status='pending'",
                delete_rows,
            ).rowcount
        return updated, deleted

    def complete_order(self, code: str, completed_at: datetime) -> bool:
        with self.connection:
            cursor = self.connection.execute(
                "UPDATE orders SET status='completed',completed_at=? WHERE order_code=? AND status='pending'",
                (completed_at.isoformat(), code),
            )
        return cursor.rowcount == 1

    def get_or_create_next_sync_date(self, initial: date) -> date:
        row = self.connection.execute("SELECT value FROM sync_state WHERE key='next_sync_date'").fetchone()
        if row is None:
            with self.connection:
                self.connection.execute(
                    "INSERT INTO sync_state(key,value) VALUES('next_sync_date',?)", (initial.isoformat(),)
                )
            return initial
        return date.fromisoformat(row["value"])

    def set_next_sync_date(self, value: date) -> None:
        with self.connection:
            self.connection.execute(
                "INSERT INTO sync_state(key,value) VALUES('next_sync_date',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (value.isoformat(),)
            )

    def commit_discovered_range(
        self, normal_orders: list[dict], excluded_codes: list[str], voided_codes: list[str],
        next_date: date, discovered_at: datetime,
    ) -> int:
        unique_orders: dict[str, dict] = {}
        for order in normal_orders:
            unique_orders.setdefault(str(order["orderCode"]), order)
        rows = [
            (code, discovered_at.isoformat(), order.get("addTime"), order.get("updateTime"),
             order.get("serviceAdminName"))
            for code, order in unique_orders.items()
        ]
        with self.connection:
            before = self.connection.total_changes
            self.connection.executemany(
                "INSERT OR IGNORE INTO orders("
                "order_code,status,discovered_at,source_add_time,source_update_time,operator"
                ") VALUES(?,'pending',?,?,?,?)",
                rows,
            )
            inserted = self.connection.total_changes - before
            self.connection.executemany(
                "UPDATE orders SET source_add_time=?,source_update_time=?,operator=? "
                "WHERE order_code=? AND status='pending'",
                [(row[2], row[3], row[4], row[0]) for row in rows],
            )
            self.connection.executemany(
                "DELETE FROM orders WHERE order_code=? AND status='pending'",
                [(str(code),) for code in dict.fromkeys(excluded_codes)],
            )
            self.connection.executemany(
                "UPDATE orders SET status='voided' WHERE order_code=? AND status='pending'",
                [(str(code),) for code in dict.fromkeys(voided_codes)],
            )
            self.connection.execute(
                "INSERT INTO sync_state(key,value) VALUES('next_sync_date',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (next_date.isoformat(),)
            )
        return inserted

    def get_feishu_resource(self):
        row = self.connection.execute(
            "SELECT app_token,table_id,base_url FROM feishu_resource WHERE singleton=1"
        ).fetchone()
        return None if row is None else (row["app_token"], row["table_id"], row["base_url"])

    def set_feishu_resource(self, app_token: str, table_id: str, base_url: str) -> None:
        with self.connection:
            self.connection.execute(
                "INSERT INTO feishu_resource(singleton,app_token,table_id,base_url) VALUES(1,?,?,?) "
                "ON CONFLICT(singleton) DO UPDATE SET app_token=excluded.app_token,table_id=excluded.table_id,base_url=excluded.base_url",
                (app_token, table_id, base_url),
            )
