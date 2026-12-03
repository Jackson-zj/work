# Notification Delivery Audit Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Record one durable result for every operator who should receive a pending-inventory reminder, continue after individual Feishu failures, summarize the batch in the group, and provide a read-only history query.

**Architecture:** Extend `StateStore` with an atomic SQLite delivery ledger, then add a focused `notification_delivery` domain service that builds the full recipient plan and executes every planned send. `FeishuNotifier` returns the Feishu `message_id` and exposes structured safe errors; `app.main` coordinates persistence, delivery, group summary, and aggregate failure. A separate read-only Python module and PowerShell wrapper query historical delivery evidence without initializing or mutating the database.

**Tech Stack:** Python 3.11+, SQLite, `httpx`, `pytest`, `python-dotenv`, PowerShell, Feishu IM v1 message API.

## Global Constraints

- `SENT` means Feishu returned HTTP success, business code `0`, and a non-empty `data.message_id`; it does not mean the operator read the message.
- The audit statuses are exactly `PLANNED`, `SENT`, `FAILED`, and `SKIPPED_TEST_MODE`.
- Persist the complete recipient plan in one SQLite transaction before sending any direct message.
- In test mode, only the configured operator may be `PLANNED`; every other pending operator is `SKIPPED_TEST_MODE`.
- Never hardcode `董婧` in production logic.
- Attempt every `PLANNED` recipient in stable `open_id` order after an individual send failure.
- After all attempts, send the group summary; if any direct message failed, then raise one aggregate failure so the existing task-failure path still runs.
- If a post-send audit update fails, stop immediately; a remaining `PLANNED` row means “结果未知”.
- Do not store or log App Secret, access token, Webhook URL, raw Feishu responses, message bodies, or user identifiers in errors.
- The read-only query does not display `open_id` by default and never initializes or updates the SQLite database.
- Keep all existing group, data-issue, task-failure, Base-sync, and test-recipient behavior except where this plan explicitly changes ordering and delivery failure semantics.
- Automatic tests use fakes or `httpx.MockTransport`; they never contact real Feishu services.

---

### Task 1: SQLite Delivery Ledger

**Files:**
- Modify: `app/state_store.py`
- Modify: `tests/test_state_store.py`

**Interfaces:**
- Produces: `NotificationDelivery` immutable dataclass.
- Produces: `StateStore.create_notification_deliveries(deliveries: tuple[NotificationDelivery, ...]) -> None`.
- Produces: `StateStore.mark_notification_sent(run_id: int, operator_open_id: str, message_id: str, attempted_at: datetime) -> None`.
- Produces: `StateStore.mark_notification_failed(run_id: int, operator_open_id: str, http_status: int | None, error_code: str | None, attempted_at: datetime) -> None`.
- Produces: `StateStore.get_notification_deliveries(run_id: int) -> tuple[NotificationDelivery, ...]`.

- [ ] **Step 1: Write failing migration and constraint tests**

Append to `tests/test_state_store.py`:

```python
import sqlite3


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
```

Add `import pytest` near the existing imports.

- [ ] **Step 2: Run the migration tests and verify RED**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_state_store.py -k "delivery_schema" -v
```

Expected: collection fails because `NotificationDelivery` and the delivery methods do not exist.

- [ ] **Step 3: Add the schema, immutable record, and foreign-key enforcement**

Add after `BaseMetadata` in `app/state_store.py`:

```python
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
```

Add this table to the existing `executescript` after `task_run`:

```sql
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
                    PRIMARY KEY (run_id, operator_open_id),
                    FOREIGN KEY (run_id) REFERENCES task_run(id)
                );
```

Replace `_connect` with:

```python
    def _connect(self):
        connection = sqlite3.connect(self.path)
        connection.execute("PRAGMA foreign_keys = ON")
        return connection
```

- [ ] **Step 4: Add the atomic insert test**

Append to `tests/test_state_store.py`:

```python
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
```

- [ ] **Step 5: Implement insert, guarded state transitions, and retrieval**

Add to `StateStore`:

```python
    def create_notification_deliveries(
        self, deliveries: tuple[NotificationDelivery, ...]
    ) -> None:
        with self._connect() as connection:
            connection.executemany("""
                INSERT INTO notification_delivery(
                    run_id, operator_name, operator_open_id,
                    pending_count, status, message_id,
                    http_status, error_code, attempted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                )
                for item in deliveries
            ))

    def mark_notification_sent(
        self,
        run_id: int,
        operator_open_id: str,
        message_id: str,
        attempted_at: datetime,
    ) -> None:
        if not message_id.strip():
            raise ValueError("message_id must not be blank")
        with self._connect() as connection:
            cursor = connection.execute("""
                UPDATE notification_delivery
                SET status='SENT', message_id=?, http_status=NULL,
                    error_code=NULL, attempted_at=?
                WHERE run_id=? AND operator_open_id=? AND status='PLANNED'
            """, (
                message_id,
                attempted_at.isoformat(),
                run_id,
                operator_open_id,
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
    ) -> None:
        with self._connect() as connection:
            cursor = connection.execute("""
                UPDATE notification_delivery
                SET status='FAILED', message_id=NULL, http_status=?,
                    error_code=?, attempted_at=?
                WHERE run_id=? AND operator_open_id=? AND status='PLANNED'
            """, (
                http_status,
                error_code,
                attempted_at.isoformat(),
                run_id,
                operator_open_id,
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
                       http_status, error_code, attempted_at
                FROM notification_delivery
                WHERE run_id=?
                ORDER BY operator_open_id
            """, (run_id,)).fetchall()
        return tuple(NotificationDelivery(*row) for row in rows)
```

- [ ] **Step 6: Write and pass state-transition tests**

Append:

```python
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
```

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_state_store.py -v
```

Expected: all state-store tests pass.

- [ ] **Step 7: Commit the ledger**

```powershell
git add app/state_store.py tests/test_state_store.py
git commit -m "feat: persist notification delivery audit"
```

### Task 2: Structured Feishu Delivery Evidence

**Files:**
- Modify: `app/notifier.py`
- Modify: `tests/test_notifier.py`

**Interfaces:**
- Produces: `NotificationError(message: str, *, operation: str, http_status: int | None = None, error_code: str | None = None)`.
- Produces: read-only `NotificationError.operation`, `.http_status`, and `.error_code`.
- Changes: `FeishuNotifier.send_pending_inventory(open_id: str, count: int, url: str) -> str`.
- Requires: successful direct-message JSON shaped as `{"code": 0, "data": {"message_id": "om_..."}}`.

- [ ] **Step 1: Write failing structured-error tests**

Replace the assertions in `test_direct_message_failure_is_safe_but_keeps_status_and_code` with:

```python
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
```

Add:

```python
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
```

- [ ] **Step 2: Run the structured-error tests and verify RED**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_notifier.py -k "notification_error_properties or keeps_status" -v
```

Expected: tests fail because `NotificationError` has no structured constructor or properties.

- [ ] **Step 3: Implement the safe error type and use it for Feishu operations**

Replace `NotificationError` with:

```python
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
```

Update every raise site with an operation and safe fields:

```python
raise NotificationError(
    "Feishu webhook returned an invalid response",
    operation="send_group_webhook",
) from None
```

```python
raise NotificationError(
    "Feishu authentication was rejected "
    f"(HTTP {response.status_code}, code {code})",
    operation="authenticate",
    http_status=response.status_code,
    error_code=None if code == "unknown" else str(code),
)
```

```python
raise NotificationError(
    "Feishu direct message was rejected "
    f"(HTTP {response.status_code}, code {code})",
    operation="send_direct_message",
    http_status=response.status_code,
    error_code=None if code == "unknown" else str(code),
)
```

Use the same operation without status/code for transport, JSON, or missing-key failures. Do not attach raw payloads, tokens, URLs, `open_id`, or message text.

- [ ] **Step 4: Write failing `message_id` evidence tests**

Change successful mock message responses in `test_sends_application_message_to_open_id_and_reuses_token` to return sequential IDs:

```python
        message_number = sum(
            item.url.path.endswith("/im/v1/messages")
            for item in requests
        )
        return httpx.Response(200, json={
            "code": 0,
            "data": {"message_id": f"om-{message_number}"},
        })
```

Capture and assert the results:

```python
    first_id = notifier.send_pending_inventory(
        "ou-dong", 2, "https://example.test/base"
    )
    second_id = notifier.send_pending_inventory(
        "ou-dong", 1, "https://example.test/base"
    )

    assert (first_id, second_id) == ("om-1", "om-2")
```

Add:

```python
@pytest.mark.parametrize(
    "data",
    [None, {}, {"message_id": None}, {"message_id": 123},
     {"message_id": ""}, {"message_id": "   "}],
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
```

- [ ] **Step 5: Run the evidence tests and verify RED**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_notifier.py -k "message_id or reuses_token" -v
```

Expected: success-path assertions fail because the method returns `None`; malformed evidence is still accepted.

- [ ] **Step 6: Return and validate `data.message_id`**

Change the signature and append validation after the existing HTTP/business-code check:

```python
    def send_pending_inventory(
        self, open_id: str, count: int, url: str
    ) -> str:
```

```python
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
```

- [ ] **Step 7: Run notifier tests**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_notifier.py -v
```

Expected: all notifier tests pass and no secret or user identifier appears in exception output.

- [ ] **Step 8: Commit structured delivery evidence**

```powershell
git add app/notifier.py tests/test_notifier.py
git commit -m "feat: capture Feishu delivery evidence"
```

### Task 3: Recipient Planning and Batch Delivery Service

**Files:**
- Create: `app/notification_delivery.py`
- Create: `tests/test_notification_delivery.py`

**Interfaces:**
- Consumes: pending counts keyed by `open_id`, directory mapping keyed by operator name, optional test-operator name, `run_id`, notifier, store, Base URL, and an injected clock.
- Produces: `build_notification_plan(...) -> tuple[NotificationDelivery, ...]`.
- Produces: `execute_notification_plan(...) -> DeliveryReport`.
- Produces: `format_inventory_summary(shortage_count: int, url: str, report: DeliveryReport) -> str`.
- Produces: `PendingOperatorMappingError` before audit insertion or delivery.
- Produces: `BatchNotificationError` after the group summary when `DeliveryReport.failed > 0`.

- [ ] **Step 1: Write failing plan-generation tests**

Create `tests/test_notification_delivery.py`:

```python
from datetime import UTC, datetime

import pytest


NOW = datetime(2026, 7, 24, 9, tzinfo=UTC)


def test_builds_complete_plan_with_names_and_counts():
    from app.notification_delivery import build_notification_plan

    plan = build_notification_plan(
        run_id=31,
        pending_counts={"ou-b": 2, "ou-a": 3},
        operator_ids={"张三": "ou-a", "李四": "ou-b"},
        test_operator="",
    )

    assert [
        (
            item.operator_name,
            item.operator_open_id,
            item.pending_count,
            item.status,
        )
        for item in plan
    ] == [
        ("张三", "ou-a", 3, "PLANNED"),
        ("李四", "ou-b", 2, "PLANNED"),
    ]


def test_test_mode_records_non_target_operators_as_skipped():
    from app.notification_delivery import build_notification_plan

    plan = build_notification_plan(
        31,
        {"ou-dong": 8, "ou-other": 4},
        {"董婧": "ou-dong", "其他": "ou-other"},
        "董婧",
    )

    assert [item.status for item in plan] == [
        "PLANNED", "SKIPPED_TEST_MODE"
    ]


def test_test_operator_without_pending_rows_skips_everyone():
    from app.notification_delivery import build_notification_plan

    plan = build_notification_plan(
        31,
        {"ou-other": 4},
        {"董婧": "ou-dong", "其他": "ou-other"},
        "董婧",
    )

    assert [item.status for item in plan] == [
        "SKIPPED_TEST_MODE"
    ]


def test_unknown_pending_open_id_fails_before_delivery():
    from app.notification_delivery import (
        PendingOperatorMappingError,
        build_notification_plan,
    )

    with pytest.raises(PendingOperatorMappingError):
        build_notification_plan(
            31,
            {"ou-unknown": 1},
            {"张三": "ou-a"},
            "",
        )
```

- [ ] **Step 2: Run plan-generation tests and verify RED**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_notification_delivery.py -v
```

Expected: collection fails because `app.notification_delivery` does not exist.

- [ ] **Step 3: Implement plan generation**

Create `app/notification_delivery.py` with:

```python
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime

from app.notifier import NotificationError
from app.state_store import NotificationDelivery, StateStore


class PendingOperatorMappingError(ValueError):
    pass


class BatchNotificationError(RuntimeError):
    def __init__(self, failed: int):
        super().__init__(
            f"{failed} operator notification(s) failed"
        )
        self.failed = failed


@dataclass(frozen=True, slots=True)
class DeliveryFailure:
    operator_name: str
    http_status: int | None
    error_code: str | None


@dataclass(frozen=True, slots=True)
class DeliveryReport:
    expected: int
    attempted: int
    sent: int
    failed: int
    skipped: int
    failures: tuple[DeliveryFailure, ...] = ()


def build_notification_plan(
    run_id: int,
    pending_counts: Mapping[str, int],
    operator_ids: Mapping[str, str],
    test_operator: str,
) -> tuple[NotificationDelivery, ...]:
    names_by_id: dict[str, str] = {}
    for name, open_id in operator_ids.items():
        if open_id in names_by_id and names_by_id[open_id] != name:
            raise PendingOperatorMappingError(
                "operator ID maps to multiple names"
            )
        names_by_id[open_id] = name

    missing = sorted(set(pending_counts) - set(names_by_id))
    if missing:
        raise PendingOperatorMappingError(
            "pending operator ID has no resolved name"
        )

    target_id = (
        operator_ids.get(test_operator.strip())
        if test_operator.strip()
        else None
    )
    return tuple(
        NotificationDelivery(
            run_id=run_id,
            operator_name=names_by_id[open_id],
            operator_open_id=open_id,
            pending_count=count,
            status=(
                "PLANNED"
                if not test_operator.strip() or open_id == target_id
                else "SKIPPED_TEST_MODE"
            ),
        )
        for open_id, count in sorted(pending_counts.items())
        if count > 0
    )
```

- [ ] **Step 4: Write failing batch-execution tests**

Append to `tests/test_notification_delivery.py`:

```python
class FakeNotifier:
    def __init__(self, failures=()):
        self.failures = set(failures)
        self.calls = []

    def send_pending_inventory(self, open_id, count, url):
        self.calls.append((open_id, count, url))
        if open_id in self.failures:
            from app.notifier import NotificationError
            raise NotificationError(
                "safe failure",
                operation="send_direct_message",
                http_status=400,
                error_code="230013",
            )
        return f"om-{open_id}"


def make_store(tmp_path):
    from app.state_store import StateStore

    store = StateStore(tmp_path / "state.db")
    run_id = store.start_run(NOW)
    plan = build_two_person_plan(run_id)
    store.create_notification_deliveries(plan)
    return store, run_id, plan


def build_two_person_plan(run_id):
    from app.notification_delivery import build_notification_plan

    return build_notification_plan(
        run_id,
        {"ou-a": 2, "ou-b": 3},
        {"张三": "ou-a", "李四": "ou-b"},
        "",
    )


def test_batch_continues_after_one_recipient_fails(tmp_path):
    from app.notification_delivery import execute_notification_plan

    store, run_id, plan = make_store(tmp_path)
    notifier = FakeNotifier(failures={"ou-a"})

    report = execute_notification_plan(
        plan, notifier, store, "https://example.test/base",
        lambda: NOW,
    )

    assert notifier.calls == [
        ("ou-a", 2, "https://example.test/base"),
        ("ou-b", 3, "https://example.test/base"),
    ]
    assert (report.expected, report.attempted, report.sent) == (2, 2, 1)
    assert (report.failed, report.skipped) == (1, 0)
    rows = store.get_notification_deliveries(run_id)
    assert [row.status for row in rows] == ["FAILED", "SENT"]
    assert rows[1].message_id == "om-ou-b"


def test_batch_does_not_call_skipped_recipient(tmp_path):
    from app.notification_delivery import (
        build_notification_plan,
        execute_notification_plan,
    )
    from app.state_store import StateStore

    store = StateStore(tmp_path / "state.db")
    run_id = store.start_run(NOW)
    plan = build_notification_plan(
        run_id,
        {"ou-dong": 8, "ou-other": 4},
        {"董婧": "ou-dong", "其他": "ou-other"},
        "董婧",
    )
    store.create_notification_deliveries(plan)
    notifier = FakeNotifier()

    report = execute_notification_plan(
        plan, notifier, store, "https://example.test/base",
        lambda: NOW,
    )

    assert [call[0] for call in notifier.calls] == ["ou-dong"]
    assert (report.sent, report.failed, report.skipped) == (1, 0, 1)
```

- [ ] **Step 5: Implement batch execution**

Add:

```python
def execute_notification_plan(
    plan: tuple[NotificationDelivery, ...],
    notifier,
    store: StateStore,
    url: str,
    clock: Callable[[], datetime],
) -> DeliveryReport:
    sent = 0
    failures: list[DeliveryFailure] = []
    skipped = sum(
        item.status == "SKIPPED_TEST_MODE" for item in plan
    )
    for item in plan:
        if item.status != "PLANNED":
            continue
        attempted_at = clock()
        try:
            message_id = notifier.send_pending_inventory(
                item.operator_open_id,
                item.pending_count,
                url,
            )
        except NotificationError as exc:
            store.mark_notification_failed(
                item.run_id,
                item.operator_open_id,
                exc.http_status,
                exc.error_code,
                attempted_at,
            )
            failures.append(DeliveryFailure(
                item.operator_name,
                exc.http_status,
                exc.error_code,
            ))
            continue
        store.mark_notification_sent(
            item.run_id,
            item.operator_open_id,
            message_id,
            attempted_at,
        )
        sent += 1

    attempted = sent + len(failures)
    return DeliveryReport(
        expected=len(plan),
        attempted=attempted,
        sent=sent,
        failed=len(failures),
        skipped=skipped,
        failures=tuple(sorted(
            failures,
            key=lambda item: item.operator_name,
        )),
    )
```

Do not catch exceptions from either state-update method. That makes a post-send persistence failure stop the batch and leaves the affected row `PLANNED`, which the query will label unknown.

- [ ] **Step 6: Write failing group-summary tests**

Append:

```python
def test_group_summary_contains_counts_failures_limit_and_base_link():
    from app.notification_delivery import (
        DeliveryFailure,
        DeliveryReport,
        format_inventory_summary,
    )

    failures = tuple(
        DeliveryFailure(
            f"运营{i:02d}",
            400,
            "230013",
        )
        for i in range(21)
    )
    report = DeliveryReport(22, 22, 1, 21, 0, failures)

    text = format_inventory_summary(
        207, "https://example.test/base", report
    )

    assert "当前库存预警：207 条" in text
    assert "应通知运营：22 人" in text
    assert "实际尝试：22 人" in text
    assert "私聊成功：1 人" in text
    assert "私聊失败：21 人" in text
    assert "测试模式跳过：0 人" in text
    assert text.count("HTTP 400 / code 230013") == 20
    assert "其余 1 人请查看投递审计" in text
    assert "https://example.test/base" in text


def test_success_summary_does_not_list_operator_names():
    from app.notification_delivery import (
        DeliveryReport,
        format_inventory_summary,
    )

    text = format_inventory_summary(
        8,
        "https://example.test/base",
        DeliveryReport(1, 1, 1, 0, 0),
    )

    assert "失败明细" not in text
```

- [ ] **Step 7: Implement deterministic group formatting**

Add:

```python
def _failure_text(failure: DeliveryFailure) -> str:
    details = []
    if failure.http_status is not None:
        details.append(f"HTTP {failure.http_status}")
    if failure.error_code is not None:
        details.append(f"code {failure.error_code}")
    return " / ".join(details) or "发送失败"


def format_inventory_summary(
    shortage_count: int,
    url: str,
    report: DeliveryReport,
) -> str:
    lines = [
        "【库存预警汇总】",
        "",
        f"当前库存预警：{shortage_count} 条",
        f"应通知运营：{report.expected} 人",
        f"实际尝试：{report.attempted} 人",
        f"私聊成功：{report.sent} 人",
        f"私聊失败：{report.failed} 人",
        f"测试模式跳过：{report.skipped} 人",
    ]
    if report.failures:
        lines.extend(["", "失败明细："])
        lines.extend(
            f"- {item.operator_name}：{_failure_text(item)}"
            for item in report.failures[:20]
        )
        remaining = len(report.failures) - 20
        if remaining > 0:
            lines.append(
                f"其余 {remaining} 人请查看投递审计"
            )
    lines.extend(["", f"多维表格：{url}"])
    return "\n".join(lines)
```

- [ ] **Step 8: Run the service tests**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_notification_delivery.py -v
```

Expected: all planning, delivery-continuation, skip, persistence, and formatting tests pass.

- [ ] **Step 9: Commit the delivery service**

```powershell
git add app/notification_delivery.py tests/test_notification_delivery.py
git commit -m "feat: orchestrate audited operator delivery"
```

### Task 4: Main-Flow Audit and Aggregate Failure

**Files:**
- Modify: `app/main.py`
- Modify: `app/notifier.py`
- Modify: `tests/test_main.py`
- Modify: `tests/test_notifier.py`

**Interfaces:**
- Consumes: `build_notification_plan`, `execute_notification_plan`, `format_inventory_summary`, and `BatchNotificationError`.
- Changes: `FeishuNotifier.send_inventory_summary(count: int, url: str, report: DeliveryReport) -> None`.
- Preserves: group summary via webhook and existing task-failure notification path.
- Produces: one complete audit plan before direct sends and one aggregate task failure after all planned recipients have been attempted.

- [ ] **Step 1: Update notifier summary tests to require delivery statistics**

Change the summary test call to:

```python
    from app.notification_delivery import DeliveryReport
    from app.notifier import FeishuNotifier

    FeishuNotifier(
        settings, transport=transport
    ).send_inventory_summary(
        12,
        "https://example.test/base",
        DeliveryReport(3, 2, 2, 0, 1),
    )
```

Add assertions:

```python
    assert "应通知运营：3 人" in body
    assert "实际尝试：2 人" in body
    assert "私聊成功：2 人" in body
    assert "测试模式跳过：1 人" in body
```

- [ ] **Step 2: Change the notifier summary method**

Replace `send_inventory_summary` with:

```python
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.notification_delivery import DeliveryReport


    def send_inventory_summary(
        self,
        count: int,
        url: str,
        report: "DeliveryReport",
    ) -> None:
        from app.notification_delivery import (
            format_inventory_summary,
        )

        self.send_text(
            format_inventory_summary(count, url, report)
        )
```

Keep the import local: `notification_delivery` imports `NotificationError`
from this module, so a module-level reverse import would create a cycle.

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_notifier.py -k summary -v
```

Expected: summary tests pass.

- [ ] **Step 3: Replace the main-test notifier fake with evidence-aware behavior**

In `tests/test_main.py`, make the fake store the report and return message evidence:

```python
class Notifier:
    def __init__(self, fail_direct_for=None, fail_summary=False):
        self.inventory = []
        self.summaries = []
        self.pending = []
        self.issues = []
        self.task_failures = []
        self.fail_direct_for = fail_direct_for
        self.fail_summary = fail_summary

    def send_inventory(self, value, action):
        self.inventory.append(action)

    def send_inventory_summary(self, count, url, report):
        if self.fail_summary:
            raise RuntimeError("summary unavailable")
        self.summaries.append((count, url, report))

    def send_pending_inventory(self, open_id, count, url):
        if open_id == self.fail_direct_for:
            from app.notifier import NotificationError
            raise NotificationError(
                "direct unavailable",
                operation="send_direct_message",
                http_status=400,
                error_code="230013",
            )
        self.pending.append((open_id, count, url))
        return f"om-{open_id}"

    def send_issue(self, issue, action):
        self.issues.append(action)

    def send_task_failure(self, message):
        self.task_failures.append(message)
```

Change existing summary assertions from exact two-tuples to:

```python
assert [(count, url) for count, url, _ in notifier.summaries] == [
    (1, "https://example.test/base")
]
```

For repeated summaries, use the same projection rather than weakening count or URL assertions.

- [ ] **Step 4: Write failing audited-flow integration tests**

Replace the old fail-fast test with:

```python
def test_direct_failure_continues_later_recipients_and_records_all_results(
    tmp_path,
):
    from app.inventory_sync import RemoteAlertRecord

    config = settings(tmp_path)
    notifier = Notifier(fail_direct_for="ou-a")
    store = StateStore(config.state_db_path)
    base = BaseClient(final_remote=[
        RemoteAlertRecord("a", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-a"}],
        }),
        RemoteAlertRecord("b", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-b"}],
        }),
    ])
    directory = DirectoryClient({
        "沈涛": "ou-shentao",
        "张三": "ou-a",
        "李四": "ou-b",
    })

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        store, base, directory,
    )

    assert summary.succeeded is False
    assert notifier.pending == [
        ("ou-b", 1, "https://example.test/base")
    ]
    report = notifier.summaries[0][2]
    assert (report.attempted, report.sent, report.failed) == (2, 1, 1)
    assert len(notifier.task_failures) == 1
    rows = store.get_notification_deliveries(1)
    assert [row.status for row in rows] == ["FAILED", "SENT"]
```

Add:

```python
def test_test_mode_audits_target_and_every_skipped_operator(tmp_path):
    from app.inventory_sync import RemoteAlertRecord

    config = replace(
        settings(tmp_path),
        feishu_notification_test_operator="董婧",
    )
    notifier = Notifier()
    store = StateStore(config.state_db_path)
    base = BaseClient(final_remote=[
        RemoteAlertRecord("dong", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-dong"}],
        }),
        RemoteAlertRecord("other", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-other"}],
        }),
    ])
    directory = DirectoryClient({
        "沈涛": "ou-shentao",
        "董婧": "ou-dong",
        "其他": "ou-other",
    })

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        store, base, directory,
    )

    assert summary.succeeded is True
    rows = store.get_notification_deliveries(1)
    assert [
        (row.operator_name, row.status) for row in rows
    ] == [
        ("董婧", "SENT"),
        ("其他", "SKIPPED_TEST_MODE"),
    ]
    report = notifier.summaries[0][2]
    assert (
        report.expected,
        report.attempted,
        report.sent,
        report.skipped,
    ) == (2, 1, 1, 1)
```

The `Reader` plan operator does not constrain the final Base audit mapping; the injected directory result deliberately contains both final-record IDs.

- [ ] **Step 5: Run the new main tests and verify RED**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_main.py -k "records_all_results or audits_target" -v
```

Expected: tests fail because the main flow neither creates audit rows nor continues after a direct-message failure.

- [ ] **Step 6: Integrate audited delivery into `run`**

Add imports:

```python
from app.notification_delivery import (
    BatchNotificationError,
    build_notification_plan,
    execute_notification_plan,
)
```

Replace the existing test-filter, group-summary, and direct-message loop with:

```python
        delivery_plan = build_notification_plan(
            run_id,
            pending_counts,
            operator_ids,
            settings.feishu_notification_test_operator,
        )
        store.create_notification_deliveries(delivery_plan)
        delivery_report = execute_notification_plan(
            delivery_plan,
            notifier,
            store,
            metadata.url,
            lambda: datetime.now(tz=now.tzinfo),
        )
        sent += delivery_report.sent
        notifier.send_inventory_summary(
            len(shortages),
            metadata.url,
            delivery_report,
        )
        sent += 1
        if delivery_report.failed:
            raise BatchNotificationError(
                delivery_report.failed
            )
```

Delete the old mutation of `pending_counts`; the full map must reach `build_notification_plan` so skipped recipients are recorded.

- [ ] **Step 7: Add failure-order and unknown-result tests**

Add:

```python
def test_group_summary_failure_keeps_direct_audit_results(tmp_path):
    from app.inventory_sync import RemoteAlertRecord

    config = settings(tmp_path)
    notifier = Notifier(fail_summary=True)
    store = StateStore(config.state_db_path)
    base = BaseClient(final_remote=[
        RemoteAlertRecord("a", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-shentao"}],
        }),
    ])

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier, store, base,
    )

    assert summary.succeeded is False
    assert store.get_notification_deliveries(1)[0].status == "SENT"
    assert len(notifier.task_failures) == 1


def test_audit_update_failure_stops_later_recipients(tmp_path):
    from app.inventory_sync import RemoteAlertRecord

    class FailingAuditStore(StateStore):
        def mark_notification_sent(
            self, run_id, operator_open_id, message_id, attempted_at
        ):
            raise RuntimeError("audit update unavailable")

    config = settings(tmp_path)
    notifier = Notifier()
    store = FailingAuditStore(config.state_db_path)
    base = BaseClient(final_remote=[
        RemoteAlertRecord("a", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-a"}],
        }),
        RemoteAlertRecord("b", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-b"}],
        }),
    ])
    directory = DirectoryClient({
        "张三": "ou-a",
        "李四": "ou-b",
    })

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        store, base, directory,
    )

    assert summary.succeeded is False
    assert [item[0] for item in notifier.pending] == ["ou-a"]
    assert [
        row.status for row in store.get_notification_deliveries(1)
    ] == ["PLANNED", "PLANNED"]
    assert notifier.summaries == []


def test_plan_insert_failure_sends_no_direct_message(tmp_path):
    from app.inventory_sync import RemoteAlertRecord

    class FailingPlanStore(StateStore):
        def create_notification_deliveries(self, deliveries):
            raise RuntimeError("audit insert unavailable")

    config = settings(tmp_path)
    notifier = Notifier()
    store = FailingPlanStore(config.state_db_path)
    base = BaseClient(final_remote=[
        RemoteAlertRecord("a", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-shentao"}],
        }),
    ])

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier, store, base,
    )

    assert summary.succeeded is False
    assert notifier.pending == []
    assert notifier.summaries == []
```

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_main.py -v
```

Expected: all main-flow tests pass. The prior `test_group_summary_failure_sends_no_direct_messages` expectation must be replaced because the approved design sends direct messages before the group summary.

- [ ] **Step 8: Run focused integration tests**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_state_store.py tests/test_notification_delivery.py tests/test_notifier.py tests/test_main.py -v
```

Expected: all focused tests pass.

- [ ] **Step 9: Commit the main-flow integration**

```powershell
git add app/main.py app/notifier.py tests/test_main.py tests/test_notifier.py
git commit -m "feat: audit every operator notification"
```

### Task 5: Read-Only Audit Query

**Files:**
- Create: `app/notification_audit.py`
- Create: `scripts/show_notification_audit.ps1`
- Create: `tests/test_notification_audit.py`

**Interfaces:**
- Produces: `load_notification_audit(path: Path, run_id: int | None = None) -> NotificationAudit`.
- Produces: `format_notification_audit(audit: NotificationAudit) -> str`.
- Produces: `python -m app.notification_audit [--run-id N]`.
- Produces: `.\scripts\show_notification_audit.ps1 [-RunId N]`.
- Reads: `STATE_DB_PATH` after loading local `.env`; does not require unrelated application settings.

- [ ] **Step 1: Write failing read-only query tests**

Create `tests/test_notification_audit.py`:

```python
from datetime import UTC, datetime

import pytest


NOW = datetime(2026, 7, 24, 9, tzinfo=UTC)


def seed_audit(path):
    from app.state_store import NotificationDelivery, StateStore

    store = StateStore(path)
    old_run = store.start_run(NOW)
    store.create_notification_deliveries((
        NotificationDelivery(
            old_run, "旧运营", "ou-old", 1, "SENT",
            "om-old", attempted_at=NOW.isoformat(),
        ),
    ))
    new_run = store.start_run(NOW)
    store.create_notification_deliveries((
        NotificationDelivery(
            new_run, "董婧", "ou-dong", 8, "SENT",
            "om-new", attempted_at=NOW.isoformat(),
        ),
        NotificationDelivery(
            new_run, "张三", "ou-zhang", 5, "FAILED",
            http_status=400, error_code="230013",
            attempted_at=NOW.isoformat(),
        ),
        NotificationDelivery(
            new_run, "李四", "ou-li", 3, "PLANNED",
        ),
    ))
    return old_run, new_run


def test_loads_latest_or_explicit_audit_without_writing(tmp_path):
    from app.notification_audit import load_notification_audit

    path = tmp_path / "state.db"
    old_run, new_run = seed_audit(path)
    before = path.stat().st_mtime_ns

    latest = load_notification_audit(path)
    old = load_notification_audit(path, old_run)

    assert latest.run_id == new_run
    assert old.run_id == old_run
    assert path.stat().st_mtime_ns == before


def test_query_output_hides_open_id_and_labels_planned_unknown(tmp_path):
    from app.notification_audit import (
        format_notification_audit,
        load_notification_audit,
    )

    path = tmp_path / "state.db"
    seed_audit(path)

    text = format_notification_audit(
        load_notification_audit(path)
    )

    assert "董婧" in text
    assert "张三" in text
    assert "结果未知" in text
    assert "400" in text
    assert "230013" in text
    assert "om-new" in text
    assert "ou-dong" not in text
    assert "ou-zhang" not in text


def test_missing_audit_raises_clear_error(tmp_path):
    from app.notification_audit import (
        NotificationAuditNotFound,
        load_notification_audit,
    )
    from app.state_store import StateStore

    path = tmp_path / "state.db"
    StateStore(path)

    with pytest.raises(NotificationAuditNotFound):
        load_notification_audit(path)
```

- [ ] **Step 2: Run query tests and verify RED**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_notification_audit.py -v
```

Expected: collection fails because `app.notification_audit` does not exist.

- [ ] **Step 3: Implement immutable read-only loading**

Create `app/notification_audit.py`:

```python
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
        rows = connection.execute("""
            SELECT run_id, operator_name, operator_open_id,
                   pending_count, status, message_id,
                   http_status, error_code, attempted_at
            FROM notification_delivery
            WHERE run_id=?
            ORDER BY CASE status
                WHEN 'FAILED' THEN 0
                WHEN 'PLANNED' THEN 1
                WHEN 'SENT' THEN 2
                ELSE 3
            END, operator_name, operator_open_id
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
```

Opening with `mode=ro` is required; do not reuse `StateStore`, because its constructor performs schema initialization.

- [ ] **Step 4: Implement deterministic text formatting**

Add:

```python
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
            str(item.pending_count),
            status,
            "" if item.http_status is None
            else str(item.http_status),
            item.error_code or "",
            item.message_id or "",
        ))
    headers = ("运营", "待处理数", "状态", "HTTP", "错误码", "Message ID")
    widths = [
        max(len(headers[index]), *(len(row[index]) for row in rows))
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
```

- [ ] **Step 5: Add and test the command-line entry point**

Append:

```python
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
    except (NotificationAuditNotFound, sqlite3.Error, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(format_notification_audit(audit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

Append to the test file:

```python
def test_cli_reads_state_path_and_returns_nonzero_for_missing_audit(
    tmp_path, monkeypatch, capsys
):
    from app.notification_audit import main
    from app.state_store import StateStore

    path = tmp_path / "state.db"
    StateStore(path)
    monkeypatch.setenv("STATE_DB_PATH", str(path))

    assert main([]) == 1
    assert "未找到" in capsys.readouterr().err
```

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_notification_audit.py -v
```

Expected: all read-only query tests pass.

- [ ] **Step 6: Add the PowerShell wrapper**

Create `scripts/show_notification_audit.ps1`:

```powershell
param(
    [int]$RunId
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $Python)) {
    throw "Python virtual environment not found: $Python"
}

$Arguments = @("-m", "app.notification_audit")
if ($PSBoundParameters.ContainsKey("RunId")) {
    $Arguments += @("--run-id", $RunId)
}

Push-Location $ProjectRoot
try {
    & $Python @Arguments
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
```

Run a syntax check without querying production data:

```powershell
$errors = $null
[System.Management.Automation.Language.Parser]::ParseFile(
  (Resolve-Path .\scripts\show_notification_audit.ps1),
  [ref]$null,
  [ref]$errors
) | Out-Null
$errors
```

Expected: no parser errors.

- [ ] **Step 7: Commit the read-only query**

```powershell
git add app/notification_audit.py scripts/show_notification_audit.ps1 tests/test_notification_audit.py
git commit -m "feat: query notification delivery audit"
```

### Task 6: Operations Documentation and Full Verification

**Files:**
- Modify: `README.md`
- Modify: `docs/pilot-checklist.md`

**Interfaces:**
- Documents: success evidence, `SENT` versus read status, test-mode audit behavior, failure continuation, group counts, and audit query commands.
- Preserves: current `.env.example`; no new configuration variable is required.

- [ ] **Step 1: Update README behavior and troubleshooting**

After the paragraph describing direct reminders, add:

```markdown
每次运行会在 SQLite 中为所有应通知运营记录投递状态。`SENT` 表示飞书已接受消息并返回 `message_id`，不代表运营已经阅读；`FAILED` 表示发送失败，`SKIPPED_TEST_MODE` 表示测试模式主动跳过，`PLANNED` 表示发送结果未知。单人发送失败不会阻止后续运营，但所有人尝试完成并发送群汇总后，任务仍会进入失败路径。
```

Add under “验证与运行”:

````markdown
查询最近一次私聊投递审计：

```powershell
.\scripts\show_notification_audit.ps1
```

查询指定运行：

```powershell
.\scripts\show_notification_audit.ps1 -RunId 31
```

查询默认不展示运营 `open_id`。排查时以每人的状态和 `Message ID` 判断飞书是否接受了消息；`PLANNED` 必须按“结果未知”处理，不能直接判断为漏发或成功。
````

Update the operations backup bullet so it explicitly includes operator name, `open_id`, and Feishu `message_id` audit data and reminds operators to restrict access to the SQLite file.

- [ ] **Step 2: Extend the pilot checklist**

Append to `docs/pilot-checklist.md`:

```markdown
## 逐人投递审计

- [ ] 董婧测试模式运行后，群汇总显示完整应通知人数、实际尝试 1 人、成功 1 人，其余为测试跳过。
- [ ] `.\scripts\show_notification_audit.ps1` 显示董婧为 `SENT` 且有非空 `Message ID`。
- [ ] 同一次运行中的其他待处理运营显示为 `SKIPPED_TEST_MODE`。
- [ ] 查询输出不包含任何运营 `open_id`。
- [ ] 使用模拟失败验证单人 `FAILED` 后，后续运营仍被尝试，群汇总人数与 SQLite 聚合结果一致。
- [ ] 清空 `FEISHU_NOTIFICATION_TEST_OPERATOR` 前再次确认自建应用可用范围覆盖全部运营。
```

- [ ] **Step 3: Run focused tests**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_state_store.py tests/test_notification_delivery.py tests/test_notification_audit.py tests/test_notifier.py tests/test_main.py -v --basetemp "$env:TEMP\inventory-alert-audit-$PID" -p no:cacheprovider
```

Expected: all focused tests pass with no failures.

- [ ] **Step 4: Run the full suite**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest -v --basetemp "$env:TEMP\inventory-alert-full-$PID" -p no:cacheprovider
```

Expected: the complete suite passes with no failures.

- [ ] **Step 5: Check migration and query against a disposable database**

Run:

```powershell
$AuditTemp = Join-Path $env:TEMP "inventory-alert-audit-smoke-$PID.db"
$env:STATE_DB_PATH = $AuditTemp
.\.venv\Scripts\python.exe -c "from datetime import datetime, timezone; from pathlib import Path; from app.state_store import NotificationDelivery, StateStore; p=Path(r'$AuditTemp'); s=StateStore(p); r=s.start_run(datetime.now(timezone.utc)); s.create_notification_deliveries((NotificationDelivery(r, '董婧', 'ou-test', 8, 'SENT', 'om-test'),)); print(r)"
.\scripts\show_notification_audit.ps1
Remove-Item -LiteralPath $AuditTemp
```

Expected: the wrapper prints one `SENT` row with pending count `8` and `om-test`, does not print `ou-test`, and the disposable database is removed afterward.

- [ ] **Step 6: Review scope, secrets, and formatting**

Run:

```powershell
git diff --check
git status --short
rg -n "app-secret|tenant-secret-token|ou-dong|ou-test" app scripts README.md docs\pilot-checklist.md
rg -n "董婧" app
```

Expected:

- `git diff --check` has no output.
- Secret and test-ID literals appear only in tests, never production modules, scripts, README, or pilot checklist.
- `董婧` does not appear in production code.
- Only files listed by this plan are modified.

- [ ] **Step 7: Commit documentation**

```powershell
git add README.md docs/pilot-checklist.md
git commit -m "docs: explain notification delivery audit"
```

- [ ] **Step 8: Record final verification**

Run:

```powershell
git status --short --branch
git log -7 --oneline
```

Expected: the worktree is clean and recent history contains the ledger, Feishu evidence, delivery service, main integration, query, and documentation commits.
