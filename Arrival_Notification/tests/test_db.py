import sqlite3
from datetime import date, datetime, timezone

from arrival_notification.db import Repository


NOW = datetime(2026, 8, 4, tzinfo=timezone.utc)


def make_repo(tmp_path):
    repo = Repository(tmp_path / "state.sqlite3")
    repo.initialize()
    return repo


def make_legacy_repo(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript("""
    CREATE TABLE orders (
      order_code TEXT PRIMARY KEY,
      status TEXT NOT NULL CHECK(status IN ('pending','completed')),
      discovered_at TEXT NOT NULL,
      source_add_time TEXT,
      source_update_time TEXT,
      completed_at TEXT,
      last_checked_at TEXT,
      last_error TEXT
    );
    INSERT INTO orders(order_code,status,discovered_at)
    VALUES('PENDING','pending','2026-08-01T00:00:00+00:00'),
          ('DONE','completed','2026-08-01T00:00:00+00:00');
    """)
    connection.close()
    repo = Repository(path)
    repo.initialize()
    return repo


def make_current_repo_without_operator(tmp_path):
    path = tmp_path / "current.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript("""
    CREATE TABLE orders (
      order_code TEXT PRIMARY KEY,
      status TEXT NOT NULL CHECK(status IN ('pending','completed','voided')),
      discovered_at TEXT NOT NULL,
      source_add_time TEXT,
      source_update_time TEXT,
      completed_at TEXT,
      last_checked_at TEXT,
      last_error TEXT
    );
    INSERT INTO orders(order_code,status,discovered_at)
    VALUES('PENDING','pending','2026-08-01T00:00:00+00:00');
    """)
    connection.close()
    repo = Repository(path)
    repo.initialize()
    return repo


def test_pending_import_is_idempotent_and_text_safe(tmp_path):
    repo = make_repo(tmp_path)
    repo.upsert_pending_orders(["20260721132619168596", "20260721132619168596", "000123"], NOW)
    assert repo.pending_order_codes() == ["000123", "20260721132619168596"]


def test_completed_order_is_no_longer_pending(tmp_path):
    repo = make_repo(tmp_path)
    repo.upsert_pending_orders(["A1"], NOW)
    assert repo.complete_order("A1", NOW) is True
    assert repo.complete_order("A1", NOW) is False
    assert repo.pending_order_codes() == []


def test_sync_cursor_persists(tmp_path):
    repo = make_repo(tmp_path)
    assert repo.get_or_create_next_sync_date(date(2026, 7, 30)) == date(2026, 7, 30)
    repo.set_next_sync_date(date(2026, 7, 31))
    assert repo.get_or_create_next_sync_date(date(2020, 1, 1)) == date(2026, 7, 31)


def test_feishu_resource_round_trip(tmp_path):
    repo = make_repo(tmp_path)
    assert repo.get_feishu_resource() is None
    repo.set_feishu_resource("app", "table", "https://base")
    assert repo.get_feishu_resource() == ("app", "table", "https://base")


def test_initialize_migrates_legacy_status_constraint_without_data_loss(tmp_path):
    repo = make_legacy_repo(tmp_path)

    with repo.connection:
        repo.connection.execute("UPDATE orders SET status='voided' WHERE order_code='PENDING'")
    repo.initialize()

    rows = repo.connection.execute(
        "SELECT order_code,status FROM orders ORDER BY order_code"
    ).fetchall()
    assert [(row["order_code"], row["status"]) for row in rows] == [
        ("DONE", "completed"),
        ("PENDING", "voided"),
    ]


def test_initialize_adds_operator_to_current_database_without_data_loss(tmp_path):
    repo = make_current_repo_without_operator(tmp_path)

    columns = {row["name"] for row in repo.connection.execute("PRAGMA table_info(orders)")}
    row = repo.connection.execute(
        "SELECT order_code,status,operator FROM orders"
    ).fetchone()

    assert "operator" in columns
    assert tuple(row) == ("PENDING", "pending", None)


def test_initialize_legacy_database_adds_nullable_operator(tmp_path):
    repo = make_legacy_repo(tmp_path)

    rows = repo.connection.execute(
        "SELECT order_code,status,operator FROM orders ORDER BY order_code"
    ).fetchall()

    assert [tuple(row) for row in rows] == [
        ("DONE", "completed", None),
        ("PENDING", "pending", None),
    ]


def test_initialize_pending_operators_updates_and_deletes_only_pending(tmp_path):
    repo = make_repo(tmp_path)
    repo.upsert_pending_orders(["KEEP", "DROP", "DONE", "VOID"], NOW)
    repo.complete_order("DONE", NOW)
    repo.commit_discovered_range([], [], ["VOID"], date(2026, 8, 5), NOW)

    updated, deleted = repo.initialize_pending_operators(
        {"KEEP": "运营甲", "DONE": "运营甲"},
        ["DROP", "DONE", "VOID"],
    )

    rows = repo.connection.execute(
        "SELECT order_code,status,operator FROM orders ORDER BY order_code"
    ).fetchall()
    assert (updated, deleted) == (1, 1)
    assert [tuple(row) for row in rows] == [
        ("DONE", "completed", None),
        ("KEEP", "pending", "运营甲"),
        ("VOID", "voided", None),
    ]


def test_commit_discovered_range_inserts_new_and_voids_only_pending(tmp_path):
    repo = make_repo(tmp_path)
    repo.upsert_pending_orders(["EXISTING", "TO-VOID"], NOW)
    assert repo.complete_order("EXISTING", NOW) is True

    inserted = repo.commit_discovered_range(
        [
            {"orderCode": "NEW", "addTime": "outside", "updateTime": "u1"},
            {"orderCode": "EXISTING", "addTime": "replacement", "updateTime": "u2"},
        ],
        [], ["TO-VOID", "MISSING", "EXISTING"],
        date(2026, 8, 5),
        NOW,
    )

    rows = repo.connection.execute(
        "SELECT order_code,status,source_add_time FROM orders ORDER BY order_code"
    ).fetchall()
    assert inserted == 1
    assert [(row["order_code"], row["status"], row["source_add_time"]) for row in rows] == [
        ("EXISTING", "completed", None),
        ("NEW", "pending", "outside"),
        ("TO-VOID", "voided", None),
    ]
    assert repo.pending_order_codes() == ["NEW"]
    assert repo.get_or_create_next_sync_date(date.min) == date(2026, 8, 5)
