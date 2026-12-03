from datetime import UTC, datetime
from decimal import Decimal
import sqlite3

import pytest

from app.models import ProductKey


NOW = datetime(2026, 8, 1, tzinfo=UTC)
KEY = ProductKey("B0192VWSSY", "WD0000008")


def event(amount=None, fingerprint=""):
    from app.state_store import AlertEvent
    return AlertEvent("SHORTAGE", KEY, Decimal(str(amount)) if amount is not None else None, fingerprint)


def delivery(run_id, open_id="ou-a", status="PLANNED"):
    from app.state_store import NotificationDelivery

    return NotificationDelivery(
        run_id=run_id,
        operator_name="张三",
        operator_open_id=open_id,
        pending_count=3,
        status=status,
    )


def test_delivery_schema_upgrades_existing_database(tmp_path):
    path = tmp_path / "state.db"
    with sqlite3.connect(path) as connection:
        connection.execute("""
            CREATE TABLE task_run (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                succeeded INTEGER,
                summary TEXT
            )
        """)
        connection.execute(
            "INSERT INTO task_run(started_at) VALUES (?)",
            (NOW.isoformat(),),
        )

    from app.state_store import StateStore

    store = StateStore(path)
    store.create_notification_deliveries((delivery(1),))

    assert store.get_notification_deliveries(1) == (delivery(1),)


def test_delivery_schema_enforces_status_and_task_run_foreign_key(tmp_path):
    from app.state_store import StateStore

    store = StateStore(tmp_path / "state.db")
    run_id = store.start_run(NOW)

    with pytest.raises(sqlite3.IntegrityError):
        store.create_notification_deliveries(
            (delivery(run_id, status="INVALID"),)
        )
    with pytest.raises(sqlite3.IntegrityError):
        store.create_notification_deliveries((delivery(999),))


def test_complete_delivery_plan_is_atomic(tmp_path):
    from app.state_store import StateStore

    store = StateStore(tmp_path / "state.db")
    run_id = store.start_run(NOW)

    with pytest.raises(sqlite3.IntegrityError):
        store.create_notification_deliveries((
            delivery(run_id, "ou-a"),
            delivery(run_id, "ou-a"),
        ))

    assert store.get_notification_deliveries(run_id) == ()


def test_delivery_transitions_capture_success_and_safe_failure(tmp_path):
    from app.state_store import StateStore

    store = StateStore(tmp_path / "state.db")
    run_id = store.start_run(NOW)
    store.create_notification_deliveries((
        delivery(run_id, "ou-a"),
        delivery(run_id, "ou-b"),
    ))

    store.mark_notification_sent(run_id, "ou-a", "om-123", NOW)
    store.mark_notification_failed(run_id, "ou-b", 400, "230013", NOW)

    sent, failed = store.get_notification_deliveries(run_id)
    assert (sent.status, sent.message_id, sent.attempted_at) == (
        "SENT", "om-123", NOW.isoformat()
    )
    assert (
        failed.status,
        failed.http_status,
        failed.error_code,
        failed.attempted_at,
    ) == ("FAILED", 400, "230013", NOW.isoformat())


def test_delivery_transition_rejects_non_planned_row(tmp_path):
    from app.state_store import StateStore

    store = StateStore(tmp_path / "state.db")
    run_id = store.start_run(NOW)
    store.create_notification_deliveries((
        delivery(run_id, status="SKIPPED_TEST_MODE"),
    ))

    with pytest.raises(RuntimeError, match="not PLANNED"):
        store.mark_notification_sent(run_id, "ou-a", "om-123", NOW)


def test_new_shortage_sends(tmp_path):
    from app.state_store import StateStore
    assert StateStore(tmp_path / "state.db").decide(event(10)).action == "OPEN"


def test_same_or_smaller_shortage_is_suppressed(tmp_path):
    from app.state_store import StateStore
    store = StateStore(tmp_path / "state.db")
    store.mark_sent(event(10), NOW)
    assert store.decide(event(10)).action == "SUPPRESS"
    assert store.decide(event(9)).action == "SUPPRESS"


def test_larger_shortage_resends_and_recovery_closes(tmp_path):
    from app.state_store import AlertEvent, StateStore
    store = StateStore(tmp_path / "state.db")
    store.mark_sent(event(10), NOW)
    assert store.decide(event(11)).action == "UPDATE"
    resolved = AlertEvent("SHORTAGE", KEY, None, "", resolved=True)
    assert store.decide(resolved).action == "RESOLVE"


def test_changed_issue_fingerprint_resends(tmp_path):
    from app.state_store import AlertEvent, StateStore
    store = StateStore(tmp_path / "state.db")
    first = AlertEvent("DATA_ISSUE", KEY, None, "one")
    store.mark_sent(first, NOW)
    assert store.decide(first).action == "SUPPRESS"
    assert store.decide(AlertEvent("DATA_ISSUE", KEY, None, "two")).action == "UPDATE"


def test_run_audit_records_completion(tmp_path):
    from app.state_store import StateStore
    store = StateStore(tmp_path / "state.db")
    run_id = store.start_run(NOW)
    store.finish_run(run_id, NOW, True, {"plans": 2, "notifications": 1})
    audit = store.get_run(run_id)
    assert audit["succeeded"] is True
    assert audit["summary"]["plans"] == 2


def test_sheet_metadata_round_trips(tmp_path):
    from app.state_store import SheetMetadata, StateStore

    store = StateStore(tmp_path / "state.db")
    expected = SheetMetadata("sheet-token", "sheet-id", "https://example.test/sheet", 8)

    assert store.get_sheet_metadata() is None
    store.save_sheet_metadata(expected)

    assert store.get_sheet_metadata() == expected


def test_base_metadata_round_trips_without_replacing_sheet_metadata(tmp_path):
    from app.state_store import BaseMetadata, SheetMetadata, StateStore

    store = StateStore(tmp_path / "state.db")
    sheet = SheetMetadata("sheet-token", "sheet-id", "https://example.test/sheet", 8)
    base = BaseMetadata(
        "app-token",
        "tbl-token",
        "https://example.test/base/one",
        (("asin", "fld-asin"), ("status", "fld-status")),
        (("complete", "wkf-complete"), ("reopen", "wkf-reopen")),
    )
    store.save_sheet_metadata(sheet)

    assert store.get_base_metadata() is None
    store.save_base_metadata(base)

    assert store.get_base_metadata() == base
    assert store.get_sheet_metadata() == sheet


def test_base_metadata_is_stored_independently_by_dataset(tmp_path):
    from app.state_store import BaseMetadata, StateStore

    store = StateStore(tmp_path / "state.db")
    de = BaseMetadata("base", "table-de", "url")
    uk = BaseMetadata("base", "table-uk", "url")

    store.save_base_metadata(de, "department1_de")
    store.save_base_metadata(uk, "department1_uk")

    assert store.get_base_metadata("department1_de") == de
    assert store.get_base_metadata("department1_uk") == uk
    assert store.get_base_metadata() is None
