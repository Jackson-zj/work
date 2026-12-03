# Sync Range Order Status Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Synchronize the complete outstanding date range in one operation and use Saihe `OrderStatus` to insert normal orders or retire voided orders.

**Architecture:** Extend the SQLite order-state constraint with `voided` through an idempotent table migration. Add one Repository transaction that inserts previously unseen normal orders, marks existing pending orders voided, advances the sync cursor, and returns the number actually inserted. Refactor `sync_complete_days()` to query the whole outstanding range once, validate and classify every normalized response row, then invoke that atomic Repository boundary.

**Tech Stack:** Python 3.13, sqlite3, dataclasses, pytest, `zoneinfo`.

## Global Constraints

- Query from `next_sync_date 00:00:00` through yesterday `23:59:59` once per run.
- Do not filter by `addTime`.
- `OrderStatus=0` inserts only missing orders as `pending`.
- `OrderStatus=2` changes only existing `pending` orders to `voided`.
- `OrderStatus=-1/1/3/4/5` is valid and ignored.
- Missing, non-integer, or out-of-range status fails the complete range without advancing the cursor.
- Existing `completed` and `voided` orders never appear in `pending_order_codes()`.
- Do not change Saihe pagination, authentication, retries, inventory behavior, or Base behavior.

---

### Task 1: Migrate SQLite and Commit a Range Atomically

**Files:**
- Modify: `src/arrival_notification/db.py:7-89`
- Test: `tests/test_db.py`

**Interfaces:**
- Consumes: normalized status-zero order dictionaries containing `orderCode`, optional `addTime`, and optional `updateTime`; a collection of status-two order codes; the next cursor date; and discovery timestamp.
- Produces: `Repository.commit_discovered_range(normal_orders: list[dict], voided_codes: list[str], next_date: date, discovered_at: datetime) -> int`, returning only newly inserted order count.
- Preserves: `Repository.pending_order_codes()` continues to expose only `status='pending'`.

- [ ] **Step 1: Write failing tests for migration and atomic status processing**

Add a helper that creates the legacy schema before `Repository.initialize()`:

```python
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
```

Add these behavior tests:

```python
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


def test_commit_discovered_range_inserts_new_and_voids_only_pending(tmp_path):
    repo = make_repo(tmp_path)
    repo.upsert_pending_orders(["EXISTING", "TO-VOID"], NOW)
    assert repo.complete_order("EXISTING", NOW) is True

    inserted = repo.commit_discovered_range(
        [
            {"orderCode": "NEW", "addTime": "outside", "updateTime": "u1"},
            {"orderCode": "EXISTING", "addTime": "replacement", "updateTime": "u2"},
        ],
        ["TO-VOID", "MISSING", "EXISTING"],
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
```

Import `sqlite3` in `tests/test_db.py`. These tests catch missing constraint migration, destructive migration, overwriting existing orders, voiding completed orders, counting ignored inserts, and exposing voided orders downstream.

- [ ] **Step 2: Run the new database tests and verify RED**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_db.py::test_initialize_migrates_legacy_status_constraint_without_data_loss tests\test_db.py::test_commit_discovered_range_inserts_new_and_voids_only_pending -q
```

Expected: migration fails when writing `voided`, and the range commit method is missing.

- [ ] **Step 3: Add the new schema constraint and idempotent migration**

Extract the orders definition so initialization and migration share one source:

```python
ORDERS_SCHEMA = """
CREATE TABLE orders (
  order_code TEXT PRIMARY KEY,
  status TEXT NOT NULL CHECK(status IN ('pending','completed','voided')),
  discovered_at TEXT NOT NULL,
  source_add_time TEXT,
  source_update_time TEXT,
  completed_at TEXT,
  last_checked_at TEXT,
  last_error TEXT
)
"""
```

Use `CREATE TABLE IF NOT EXISTS orders` with the same columns in `SCHEMA`. After `executescript(SCHEMA)`, call a private migration:

```python
    def _migrate_orders_status(self) -> None:
        row = self.connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='orders'"
        ).fetchone()
        if row is None or "'voided'" in str(row["sql"]):
            return
        with self.connection:
            self.connection.execute("ALTER TABLE orders RENAME TO orders_legacy")
            self.connection.execute(ORDERS_SCHEMA)
            self.connection.execute(
                "INSERT INTO orders SELECT * FROM orders_legacy"
            )
            self.connection.execute("DROP TABLE orders_legacy")
```

`initialize()` must execute the current schema first and then `_migrate_orders_status()`. Repeated initialization must take the early return and preserve rows.

- [ ] **Step 4: Implement the atomic range commit**

Replace `commit_discovered_day()` with:

```python
    def commit_discovered_range(
        self, normal_orders: list[dict], voided_codes: list[str],
        next_date: date, discovered_at: datetime,
    ) -> int:
        unique_orders: dict[str, dict] = {}
        for order in normal_orders:
            unique_orders.setdefault(str(order["orderCode"]), order)
        rows = [
            (str(order["orderCode"]), discovered_at.isoformat(),
             order.get("addTime"), order.get("updateTime"))
            for order in unique_orders.values()
        ]
        with self.connection:
            before = self.connection.total_changes
            self.connection.executemany(
                "INSERT OR IGNORE INTO orders("
                "order_code,status,discovered_at,source_add_time,source_update_time"
                ") VALUES(?,'pending',?,?,?)",
                rows,
            )
            inserted = self.connection.total_changes - before
            self.connection.executemany(
                "UPDATE orders SET status='voided' "
                "WHERE order_code=? AND status='pending'",
                [(str(code),) for code in dict.fromkeys(voided_codes)],
            )
            self.connection.execute(
                "INSERT INTO sync_state(key,value) VALUES('next_sync_date',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (next_date.isoformat(),),
            )
        return inserted
```

Deduplicate normal rows by order code before `executemany` so repeated API rows do not affect the inserted count or perform redundant statements. Preserve the first normalized row for each code with `dict.setdefault()`.

- [ ] **Step 5: Run all database tests and verify GREEN**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_db.py -q
```

Expected: all database tests pass.

- [ ] **Step 6: Commit the Repository behavior**

```powershell
git add src/arrival_notification/db.py tests/test_db.py
git commit -m "feat: persist voided order status"
```

### Task 2: Query and Commit the Complete Outstanding Range

**Files:**
- Modify: `src/arrival_notification/sync.py:1-29`
- Test: `tests/test_core.py`

**Interfaces:**
- Consumes: `source.list_updated(start: datetime, end: datetime) -> list[dict]` with normalized `orderCode` and `orderStatus` keys; `Repository.commit_discovered_range()` from Task 1.
- Produces: unchanged public signature `sync_complete_days(repo, source, today, timezone, initial_date) -> int`, returning the number of newly inserted normal orders.

- [ ] **Step 1: Replace the daily-filter test with a failing complete-range status test**

Replace `test_sync_filters_add_time_and_stops_before_today` with:

```python
def test_sync_queries_complete_range_once_and_applies_order_status(tmp_path):
    repo = Repository(tmp_path / "db.sqlite3"); repo.initialize()
    repo.upsert_pending_orders(["VOID"], NOW)
    calls = []

    class Source:
        def list_updated(self, start, end):
            calls.append((start, end))
            return [
                {"orderCode": "NORMAL", "orderStatus": 0,
                 "addTime": "2020-01-01 00:00:00", "updateTime": "2026-08-04 12:00:00"},
                {"orderCode": "VOID", "orderStatus": 2, "addTime": "", "updateTime": ""},
                {"orderCode": "DRAFT", "orderStatus": -1, "addTime": "", "updateTime": ""},
                {"orderCode": "REVIEW", "orderStatus": 1, "addTime": "", "updateTime": ""},
                {"orderCode": "LOCKED", "orderStatus": 3, "addTime": "", "updateTime": ""},
                {"orderCode": "SHIP-LOCKED", "orderStatus": 4, "addTime": "", "updateTime": ""},
                {"orderCode": "FINISHED", "orderStatus": 5, "addTime": "", "updateTime": ""},
            ]

    inserted = sync_complete_days(
        repo, Source(), date(2026, 8, 5), TZ, date(2026, 7, 30)
    )

    assert inserted == 1
    assert calls == [(
        datetime(2026, 7, 30, 0, 0, tzinfo=TZ),
        datetime(2026, 8, 4, 23, 59, 59, tzinfo=TZ),
    )]
    assert repo.pending_order_codes() == ["NORMAL"]
    assert repo.get_or_create_next_sync_date(date.min) == date(2026, 8, 5)
```

This proves the original cross-day bug is fixed: the normal order is inserted even though its `addTime` is outside the query range.

- [ ] **Step 2: Add failing table-driven validation tests**

Add:

```python
@pytest.mark.parametrize("row", [
    {"orderCode": "A"},
    {"orderCode": "A", "orderStatus": "draft"},
    {"orderCode": "A", "orderStatus": -2},
    {"orderCode": "A", "orderStatus": 6},
])
def test_invalid_order_status_does_not_advance_range(tmp_path, row):
    repo = Repository(tmp_path / "db.sqlite3"); repo.initialize()

    class Source:
        def list_updated(self, start, end): return [row]

    with pytest.raises(SyncError, match=r"failed to sync 2026-07-30\.\.2026-08-04"):
        sync_complete_days(repo, Source(), date(2026, 8, 5), TZ, date(2026, 7, 30))
    assert repo.pending_order_codes() == []
    assert repo.get_or_create_next_sync_date(date.min) == date(2026, 7, 30)
```

Update `test_failed_day_does_not_advance` to use `today=date(2026, 8, 5)`, retain `initial_date=date(2026, 7, 30)`, and assert `match=r"failed to sync 2026-07-30\.\.2026-08-04"`. Add:

```python
def test_sync_does_not_call_source_when_cursor_has_reached_today(tmp_path):
    repo = Repository(tmp_path / "db.sqlite3"); repo.initialize()
    repo.set_next_sync_date(date(2026, 8, 5))

    class Source:
        def list_updated(self, start, end):
            pytest.fail("source must not be called without a complete date")

    assert sync_complete_days(
        repo, Source(), date(2026, 8, 5), TZ, date(2026, 7, 30)
    ) == 0
```

- [ ] **Step 3: Run the focused sync tests and verify RED**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_core.py::test_sync_queries_complete_range_once_and_applies_order_status tests\test_core.py::test_invalid_order_status_does_not_advance_range tests\test_core.py::test_failed_day_does_not_advance -q
```

Expected: the range test observes multiple daily calls or wrong filtering, and invalid statuses are not rejected with the required range error.

- [ ] **Step 4: Implement one-range classification and commit**

Replace the daily loop and `_parse()` with:

```python
_VALID_ORDER_STATUSES = set(range(-1, 6))


def _order_status(row: dict) -> int:
    try:
        status = int(str(row["orderStatus"]).strip())
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("invalid OrderStatus") from exc
    if status not in _VALID_ORDER_STATUSES:
        raise ValueError("invalid OrderStatus")
    return status


def sync_complete_days(repo, source, today: date, timezone, initial_date: date) -> int:
    cursor = repo.get_or_create_next_sync_date(initial_date)
    if cursor >= today:
        return 0
    start = datetime.combine(cursor, time.min, timezone)
    last_date = today - timedelta(days=1)
    end = datetime.combine(last_date, time(23, 59, 59), timezone)
    try:
        rows = source.list_updated(start, end)
        normal_orders, voided_codes = [], []
        for row in rows:
            status = _order_status(row)
            if status == 0:
                normal_orders.append(row)
            elif status == 2:
                voided_codes.append(str(row["orderCode"]))
        return repo.commit_discovered_range(
            normal_orders, voided_codes, today, datetime.now(timezone)
        )
    except Exception as exc:
        raise SyncError(f"failed to sync {cursor}..{last_date}: {exc}") from exc
```

Do not access or compare `addTime` in the sync layer. Missing `orderCode` for a status-zero or status-two row must fail inside classification or Repository row construction and be wrapped as a range `SyncError`; ignored statuses do not require an order code because they cause no local action.

- [ ] **Step 5: Run core tests and the full suite**

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_core.py -q
.\.venv\Scripts\python.exe -m pytest -q
git diff --check
```

Expected: all tests pass, full suite has zero failures, and `git diff --check` reports no whitespace errors.

- [ ] **Step 6: Commit the range sync behavior**

```powershell
git add src/arrival_notification/sync.py tests/test_core.py
git commit -m "fix: sync complete outstanding date range"
```

### Task 3: Verify Migration and Production Cursor Behavior

**Files:**
- No code changes expected.

**Interfaces:**
- Consumes: current `runtime/arrival_notification.sqlite3`, current configuration, and the completed implementation.
- Produces: evidence that migration preserves current order counts and that a read-only API preview classifies statuses without writing or advancing the production cursor.

- [ ] **Step 1: Record current production database state read-only**

Run this read-only snapshot command before initialization; it prints only aggregate state:

```powershell
.\.venv\Scripts\python.exe -c "import sqlite3; c=sqlite3.connect('file:runtime/arrival_notification.sqlite3?mode=ro',uri=True); print({'statuses':c.execute('SELECT status,COUNT(*) FROM orders GROUP BY status ORDER BY status').fetchall(),'cursor':c.execute(\"SELECT value FROM sync_state WHERE key='next_sync_date'\").fetchone()})"
```

- [ ] **Step 2: Initialize and verify a copied database**

Use a temporary path created by pytest's temporary-directory facility or PowerShell's system temp directory. Open the live database read-only, copy it with `sqlite3.Connection.backup()`, call `Repository.initialize()` twice on the copy, then compare grouped counts. The verification script must use this structure:

```python
source = sqlite3.connect("file:runtime/arrival_notification.sqlite3?mode=ro", uri=True)
target = sqlite3.connect(copy_path)
source.backup(target)
target.close()
source_counts = source.execute(
    "SELECT status,COUNT(*) FROM orders GROUP BY status ORDER BY status"
).fetchall()
copy_repo = Repository(copy_path)
copy_repo.initialize()
copy_repo.initialize()
copy_counts = copy_repo.connection.execute(
    "SELECT status,COUNT(*) FROM orders GROUP BY status ORDER BY status"
).fetchall()
assert copy_counts == source_counts
with copy_repo.connection:
    copy_repo.connection.execute(
        "UPDATE orders SET status='voided' "
        "WHERE order_code=(SELECT order_code FROM orders WHERE status='pending' LIMIT 1)"
    )
```

Verify:

- grouped `pending/completed` counts match the source snapshot;
- the copy accepts `status='voided'`;
- `Repository.initialize()` can run twice;
- the live database remains unchanged.

- [ ] **Step 3: Preview current Saihe status classification without writes**

Read the production cursor, compute the current outstanding range, call `SaiheClient.list_updated()` once, and run `_order_status()` over the returned rows. Use `collections.Counter` and print only `{"start": ..., "end": ..., "statuses": ...}`. Do not print order data, call `commit_discovered_range()`, or advance the cursor.

- [ ] **Step 4: Run final automated verification**

```powershell
.\.venv\Scripts\python.exe -m pytest -q
git diff --check
git status --short
```

Expected: zero failures, no whitespace errors, and only intentional files are changed or committed.
