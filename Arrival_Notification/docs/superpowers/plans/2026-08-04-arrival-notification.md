# Arrival Notification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a Windows-scheduled Python application that discovers stock orders, checks warehouse 275 inventory, synchronizes actionable orders to a bot-owned Feishu Base, and sends operator and group summary cards.

**Architecture:** A synchronous application core coordinates isolated Saihe HTTP, SQLite, `lark-cli`, and webhook adapters. Pure domain functions calculate date windows, normalize SKU demand, evaluate inventory, and plan table changes; adapters handle side effects and are dependency-injected for tests.

**Tech Stack:** Python 3.11+, SQLite, requests, PyYAML, python-dotenv, openpyxl, pytest, lark-cli, PowerShell/Windows Task Scheduler.

## Global Constraints

- Fixed Saihe values: `customerId=1536`, `stockOrderType=1`, `warehouseId="275"`.
- Initial incremental date: `2026-07-30`; timezone: `Asia/Shanghai`; only complete natural days advance the cursor.
- Feishu statuses are exactly `待处理` and `已处理`; preserve user-authored notes and handled fields.
- Table owner is `REPLACE_ME` and must receive management permission.
- Daily operator notification is one card per mapped operator with a pending count and Base link.
- Group webhook summary includes total reminders, operators due, attempts, successes, failures, Base link, runtime, and overall status.
- Never log API keys, app secrets, access tokens, or the complete webhook URL.

---

## File Structure

- `pyproject.toml`: package metadata, runtime dependencies, pytest configuration, and console entry point.
- `.env.example`, `config.example.yaml`, `.gitignore`: deployment configuration contract and secret exclusions.
- `src/arrival_notification/config.py`: typed configuration loading and validation.
- `src/arrival_notification/models.py`: domain dataclasses shared across modules.
- `src/arrival_notification/db.py`: schema, transactions, order/resource/run repositories.
- `src/arrival_notification/importer.py`: idempotent initial Excel import.
- `src/arrival_notification/saihe.py`: authenticated order/inventory API adapter and pagination.
- `src/arrival_notification/inventory.py`: demand aggregation and readiness evaluation.
- `src/arrival_notification/lark_cli.py`: safe JSON subprocess wrapper and Feishu Base/IM commands.
- `src/arrival_notification/reconcile.py`: pure Base diff and completed-status reconciliation.
- `src/arrival_notification/notifications.py`: card payloads, private delivery accounting, webhook summary.
- `src/arrival_notification/app.py`, `cli.py`: orchestration, locking, logging, exit codes.
- `scripts/initialize.ps1`, `run.ps1`, `install-task.ps1`: Windows setup and scheduling.
- `tests/`: unit and adapter contract tests with no live network calls.

### Task 1: Project Skeleton and Validated Configuration

**Files:**
- Create: `pyproject.toml`
- Create: `.gitignore`
- Create: `.env.example`
- Create: `config.example.yaml`
- Create: `src/arrival_notification/__init__.py`
- Create: `src/arrival_notification/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces: `AppConfig.load(project_dir: Path) -> AppConfig`; nested immutable `SaiheConfig`, `FeishuConfig`, `RuntimeConfig`.

- [ ] **Step 1: Write failing configuration tests**

```python
def test_loads_fixed_business_values_and_operator_mapping(tmp_path, monkeypatch):
    write_config(tmp_path, customer_id=1536, warehouse_id="275", stock_order_type=1)
    set_required_env(monkeypatch)
    cfg = AppConfig.load(tmp_path)
    assert cfg.saihe.customer_id == 1536
    assert cfg.saihe.warehouse_id == "275"
    assert cfg.feishu.owner_open_id == "REPLACE_ME"
    assert cfg.operator_open_ids == {"张三": "ou_operator"}

def test_rejects_changed_fixed_business_values(tmp_path, monkeypatch):
    write_config(tmp_path, customer_id=999, warehouse_id="275", stock_order_type=1)
    set_required_env(monkeypatch)
    with pytest.raises(ConfigError, match="customer_id must be 1536"):
        AppConfig.load(tmp_path)
```

- [ ] **Step 2: Run `python -m pytest tests/test_config.py -v`; expect import failure because `config.py` does not exist.**

- [ ] **Step 3: Add package metadata and minimal validated loader**

```python
@dataclass(frozen=True)
class AppConfig:
    saihe: SaiheConfig
    feishu: FeishuConfig
    runtime: RuntimeConfig
    operator_open_ids: dict[str, str]

    @classmethod
    def load(cls, project_dir: Path) -> "AppConfig":
        load_dotenv(project_dir / ".env")
        raw = yaml.safe_load((project_dir / "config.yaml").read_text("utf-8"))
        if raw["customer_id"] != 1536:
            raise ConfigError("customer_id must be 1536")
        if str(raw["warehouse_id"]) != "275":
            raise ConfigError('warehouse_id must be "275"')
        if raw["stock_order_type"] != 1:
            raise ConfigError("stock_order_type must be 1")
        return build_config(raw, os.environ)
```

`pyproject.toml` declares `requests`, `PyYAML`, `python-dotenv`, `openpyxl`; the `test` extra declares `pytest` and `pytest-cov`. `.gitignore` excludes `.env`, `config.yaml`, `.venv/`, `runtime/`, logs, SQLite files, caches, and `.tmp/`.

- [ ] **Step 4: Run the configuration tests and the full suite; expect PASS.**
- [ ] **Step 5: Commit with `git add ... && git commit -m "chore: scaffold arrival notification app"`.**

### Task 2: Domain Models and SQLite Repository

**Files:**
- Create: `src/arrival_notification/models.py`
- Create: `src/arrival_notification/db.py`
- Test: `tests/test_db.py`

**Interfaces:**
- Produces: `OrderDetail`, `OrderLine`, `InventoryItem`, `BaseRecord`, `NotificationStats` dataclasses.
- Produces: `Repository.initialize()`, `upsert_pending_orders(codes, discovered_at)`, `pending_order_codes()`, `complete_order(code, completed_at)`, `get/set_next_sync_date()`, `get/set_feishu_resource()`, `start/finish_run()`.

- [ ] **Step 1: Write failing repository tests**

```python
def test_pending_order_import_is_idempotent_and_preserves_text(repo):
    repo.upsert_pending_orders(["20260721132619168596"] * 2, NOW)
    assert repo.pending_order_codes() == ["20260721132619168596"]

def test_complete_order_is_removed_from_pending(repo):
    repo.upsert_pending_orders(["A1"], NOW)
    repo.complete_order("A1", NOW)
    assert repo.pending_order_codes() == []

def test_sync_cursor_advances_transactionally(repo):
    assert repo.get_or_create_next_sync_date(date(2026, 7, 30)) == date(2026, 7, 30)
    repo.set_next_sync_date(date(2026, 7, 31))
    assert repo.get_or_create_next_sync_date(date(2020, 1, 1)) == date(2026, 7, 31)
```

- [ ] **Step 2: Run `python -m pytest tests/test_db.py -v`; expect missing module failure.**
- [ ] **Step 3: Implement schema and explicit repository transactions**

```python
SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
  order_code TEXT PRIMARY KEY,
  status TEXT NOT NULL CHECK(status IN ('pending','completed')),
  discovered_at TEXT NOT NULL, source_add_time TEXT, source_update_time TEXT,
  completed_at TEXT, last_checked_at TEXT, last_error TEXT
);
CREATE TABLE IF NOT EXISTS sync_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS feishu_resource (
  singleton INTEGER PRIMARY KEY CHECK(singleton=1), app_token TEXT NOT NULL,
  table_id TEXT NOT NULL, base_url TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS job_runs (
  id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT,
  status TEXT NOT NULL, discovered_orders INTEGER NOT NULL DEFAULT 0,
  pending_orders INTEGER NOT NULL DEFAULT 0, ready_orders INTEGER NOT NULL DEFAULT 0,
  operators_due INTEGER NOT NULL DEFAULT 0, dm_attempted INTEGER NOT NULL DEFAULT 0,
  dm_succeeded INTEGER NOT NULL DEFAULT 0, dm_failed INTEGER NOT NULL DEFAULT 0,
  error_summary TEXT
);
"""
```

Use `sqlite3.connect`, `row_factory=sqlite3.Row`, WAL mode, foreign keys, and `with connection:` for every write boundary.

- [ ] **Step 4: Run `python -m pytest tests/test_db.py -v`; expect PASS.**
- [ ] **Step 5: Commit with `git commit -m "feat: add sqlite state repository"`.**

### Task 3: Initial Excel Import and Natural-Day Order Discovery

**Files:**
- Create: `src/arrival_notification/importer.py`
- Create: `src/arrival_notification/sync.py`
- Test: `tests/test_importer.py`
- Test: `tests/test_sync.py`

**Interfaces:**
- Consumes: `Repository`, `AppConfig`, a `StockOrderSource.list_updated(start, end)` protocol.
- Produces: `read_initial_order_codes(path: Path) -> list[str]` and `sync_complete_days(repo, source, today, timezone, initial_date) -> int`.

- [ ] **Step 1: Write failing import and date-sync tests**

```python
def test_excel_import_reads_identifiers_as_text(sample_xlsx):
    assert read_initial_order_codes(sample_xlsx) == ["20260721132619168596", "000123"]

def test_sync_filters_by_add_time_and_stops_before_today(repo):
    source = FakeOrderSource({date(2026, 7, 30): [
        raw_order("IN", "2026-07-30 12:00:00"),
        raw_order("OUT", "2026-07-29 23:59:59"),
    ]})
    count = sync_complete_days(repo, source, date(2026, 8, 1), SHANGHAI, date(2026, 7, 30))
    assert count == 1
    assert repo.pending_order_codes() == ["IN"]
    assert repo.get_or_create_next_sync_date(date.min) == date(2026, 8, 1)

def test_failed_day_does_not_advance_cursor(repo):
    with pytest.raises(SyncError):
        sync_complete_days(repo, FailingSource(), date(2026, 7, 31), SHANGHAI, date(2026, 7, 30))
    assert repo.get_or_create_next_sync_date(date.min) == date(2026, 7, 30)
```

- [ ] **Step 2: Run the two test files; expect missing functions.**
- [ ] **Step 3: Implement read-only workbook parsing and day loop**

```python
def read_initial_order_codes(path: Path) -> list[str]:
    sheet = load_workbook(path, read_only=True, data_only=True).active
    values = []
    for _, raw_code in sheet.iter_rows(min_row=2, max_col=2, values_only=True):
        code = str(raw_code).strip() if raw_code is not None else ""
        if code:
            values.append(code)
    return list(dict.fromkeys(values))

def sync_complete_days(repo, source, today, tz, initial_date):
    cursor = repo.get_or_create_next_sync_date(initial_date)
    discovered = 0
    while cursor < today:
        start = datetime.combine(cursor, time.min, tz)
        end = datetime.combine(cursor, time(23, 59, 59), tz)
        orders = source.list_updated(start, end)
        accepted = [o for o in orders if start <= parse_saihe_time(o["addTime"], tz) <= end]
        repo.commit_discovered_day(accepted, cursor + timedelta(days=1))
        discovered += len(accepted)
        cursor += timedelta(days=1)
    return discovered
```

- [ ] **Step 4: Run focused and full tests; expect PASS.**
- [ ] **Step 5: Commit with `git commit -m "feat: import and discover stock orders"`.**

### Task 4: Saihe HTTP Adapter and Inventory Evaluation

**Files:**
- Create: `src/arrival_notification/saihe.py`
- Create: `src/arrival_notification/inventory.py`
- Test: `tests/test_saihe.py`
- Test: `tests/test_inventory.py`

**Interfaces:**
- Produces: `SaiheClient.list_updated(start, end)`, `get_order(order_code) -> OrderDetail`, `get_inventory(skus) -> dict[str, int]`.
- Produces: `aggregate_demand(lines) -> dict[str, int]`, `is_ready(order, inventory) -> bool`.

- [ ] **Step 1: Write failing pagination, payload, and readiness tests**

```python
def test_stock_order_pagination_uses_next_token(fake_session, config):
    fake_session.queue(stock_page([ORDER_A], 17), stock_page([ORDER_B], 0))
    assert [o["orderCode"] for o in SaiheClient(config, fake_session).list_updated(START, END)] == ["A", "B"]
    assert fake_session.requests[1].json["input"]["nextToken"] == 17

def test_rejects_repeating_next_token(fake_session, config):
    fake_session.queue(stock_page([], 17), stock_page([], 17))
    with pytest.raises(SaiheProtocolError, match="nextToken cycle"):
        SaiheClient(config, fake_session).list_updated(START, END)

def test_repeated_sku_demand_is_summed_and_equality_is_ready():
    order = OrderDetail("A", "", "op", NOW, NOW, [OrderLine("SKU", 2), OrderLine("SKU", 3)])
    assert aggregate_demand(order.lines) == {"SKU": 5}
    assert is_ready(order, {"SKU": 5}) is True
    assert is_ready(order, {}) is False
```

- [ ] **Step 2: Run the two test files; expect missing adapters.**
- [ ] **Step 3: Implement authenticated POST, bounded retries, pagination, parsing, and pure evaluation**

```python
def _post(self, path: str, payload: dict) -> dict:
    response = self.session.post(
        self.base_url + path,
        json=payload,
        headers={self.api_key_header: self.api_key},
        timeout=(self.connect_timeout, self.read_timeout),
    )
    response.raise_for_status()
    body = response.json()
    if body.get("status") != "success":
        raise SaiheApiError(safe_message(body))
    return body["data"]

def is_ready(order: OrderDetail, inventory: Mapping[str, int]) -> bool:
    demand = aggregate_demand(order.lines)
    return bool(demand) and all(sku in inventory and inventory[sku] >= qty for sku, qty in demand.items())
```

Inventory requests use `sku=','.join(batch)`, `pageSize=<configured batch size>`, `currentPage=1..totalPages`, and verify every response page. Duplicate SKU inventory entries raise `SaiheProtocolError`. Retry only connection/timeouts, 429, and 5xx using a configured finite backoff.

- [ ] **Step 4: Run focused and full tests; expect PASS.**
- [ ] **Step 5: Commit with `git commit -m "feat: add saihe inventory evaluation"`.**

### Task 5: lark-cli Adapter and Base Initialization

**Files:**
- Create: `src/arrival_notification/lark_cli.py`
- Test: `tests/test_lark_cli.py`

**Interfaces:**
- Produces: `LarkCli.run(args, identity="bot", stdin_json=None) -> dict`.
- Produces: `ensure_base(repo, owner_open_id) -> FeishuResource`, `list_records(resource)`, `create/update/delete_record`, `send_private_card(open_id, card)`.

- [ ] **Step 1: Write failing CLI envelope, path-safety, and initialization tests**

```python
def test_cli_accepts_only_ok_true_success(fake_runner):
    fake_runner.returns(0, '{"ok":false,"error":{"message":"denied"}}', "")
    with pytest.raises(LarkCliError, match="denied"):
        LarkCli(fake_runner).run(["base", "record", "list"])

def test_initialization_creates_once_and_grants_owner(repo, fake_lark):
    first = fake_lark.ensure_base(repo, OWNER)
    second = fake_lark.ensure_base(repo, OWNER)
    assert first == second
    assert fake_lark.created_count == 1
    assert fake_lark.granted_to == [OWNER]
```

- [ ] **Step 2: Run `python -m pytest tests/test_lark_cli.py -v`; expect missing module failure.**
- [ ] **Step 3: Implement argument-array subprocess wrapper and Base operations**

```python
def run(self, args: Sequence[str], identity: str = "bot", stdin_json: dict | None = None) -> dict:
    argv = [self.executable, *args, "--as", identity, "--format", "json"]
    completed = self.runner(argv, input=json.dumps(stdin_json) if stdin_json else None,
                            text=True, capture_output=True, check=False)
    stream = completed.stdout if completed.returncode == 0 else completed.stderr
    envelope = json.loads(stream)
    if completed.returncode != 0 or envelope.get("ok") is not True:
        raise LarkCliError(redact(envelope.get("error", {}).get("message", "lark-cli failed")))
    return envelope["data"]
```

Use schema-confirmed `lark-cli` commands for Base creation, field creation, permission grant, record CRUD, and IM cards. Pass large JSON through stdin, never shell interpolation. Persist the resource only after all eight fields and owner permission are verified. Existing-but-invalid resource raises an error rather than creating another Base.

- [ ] **Step 4: Run focused and full tests; expect PASS.**
- [ ] **Step 5: Commit with `git commit -m "feat: add feishu cli integration"`.**

### Task 6: Base Reconciliation and Completed Status

**Files:**
- Create: `src/arrival_notification/reconcile.py`
- Test: `tests/test_reconcile.py`

**Interfaces:**
- Consumes: `OrderDetail`, `BaseRecord`, `Repository`.
- Produces: `plan_base_changes(ready_orders, existing_records) -> ChangeSet`; `reconcile_completed(repo, records, now) -> list[str]`.

- [ ] **Step 1: Write failing pure diff tests**

```python
def test_diff_adds_updates_and_deletes_only_pending():
    changes = plan_base_changes(
        ready_orders={"NEW": order("NEW"), "KEEP": order("KEEP", remark="fresh")},
        existing_records={
            "KEEP": record("KEEP", status="待处理", user_note="do not overwrite"),
            "DROP": record("DROP", status="待处理"),
            "DONE": record("DONE", status="已处理"),
        },
    )
    assert [x.order_code for x in changes.create] == ["NEW"]
    assert changes.update[0].user_note == "do not overwrite"
    assert [x.order_code for x in changes.delete] == ["DROP"]

def test_completed_record_sets_completion_once(repo):
    repo.upsert_pending_orders(["DONE"], NOW)
    assert reconcile_completed(repo, {"DONE": record("DONE", "已处理")}, NOW) == ["DONE"]
    assert reconcile_completed(repo, {"DONE": record("DONE", "已处理")}, LATER) == []
```

- [ ] **Step 2: Run the test; expect missing functions.**
- [ ] **Step 3: Implement deterministic change planning and completion transaction**

```python
def plan_base_changes(ready_orders, existing_records):
    create, update, delete = [], [], []
    for code, order in sorted(ready_orders.items()):
        current = existing_records.get(code)
        (create if current is None else update).append(to_base_record(order, current))
    for code, current in sorted(existing_records.items()):
        if current.status == "待处理" and code not in ready_orders:
            delete.append(current)
    return ChangeSet(create, update, delete)
```

`to_base_record` copies user note, status, handled time, and record ID from an existing record; source fields are refreshed from Saihe.

- [ ] **Step 4: Run focused and full tests; expect PASS.**
- [ ] **Step 5: Commit with `git commit -m "feat: reconcile feishu arrival records"`.**

### Task 7: Notifications and Daily Orchestration

**Files:**
- Create: `src/arrival_notification/notifications.py`
- Create: `src/arrival_notification/app.py`
- Create: `src/arrival_notification/cli.py`
- Test: `tests/test_notifications.py`
- Test: `tests/test_app.py`

**Interfaces:**
- Produces: `notify_operators(records, mappings, base_url, sender) -> NotificationStats`.
- Produces: `build_group_card(run_summary, base_url) -> dict`; `send_group_summary(webhook_url, card)`.
- Produces: `ArrivalNotificationApp.run(now) -> RunSummary`; console commands `init` and `run`.

- [ ] **Step 1: Write failing notification accounting and failure-gating tests**

```python
def test_private_notification_counts_due_attempt_success_and_failure():
    sender = FakeSender(fails={"ou_b"})
    stats = notify_operators(records_for("A", 2, "B", 1, "UNMAPPED", 1),
                             {"A": "ou_a", "B": "ou_b"}, BASE_URL, sender)
    assert stats == NotificationStats(total_reminders=4, operators_due=3,
                                      attempted=2, succeeded=1, failed=1)

def test_table_sync_failure_skips_private_messages_but_sends_group(app_fakes):
    app_fakes.base.fail_sync = True
    with pytest.raises(BaseSyncError):
        app_fakes.app.run(NOW)
    assert app_fakes.private.cards == []
    assert app_fakes.webhook.cards[0]["status"] == "failed"
```

- [ ] **Step 2: Run the two test files; expect missing modules.**
- [ ] **Step 3: Implement cards, accounting, lock, logging, and stage orchestration**

```python
def notify_operators(records, mappings, base_url, sender):
    grouped = group_pending(records)
    stats = NotificationStats(sum(map(len, grouped.values())), len(grouped), 0, 0, 0)
    for operator, rows in grouped.items():
        open_id = mappings.get(operator)
        if not open_id:
            continue
        stats = stats.with_attempt()
        try:
            sender.send_private_card(open_id, operator_card(len(rows), base_url))
            stats = stats.with_success()
        except LarkCliError:
            stats = stats.with_failure()
    return stats
```

`ArrivalNotificationApp.run` follows the nine design stages, catches core failures only at the top boundary, always finalizes `job_runs`, always attempts the webhook summary, and re-raises core failure for a non-zero process exit. Acquire a non-blocking Windows-compatible lock file before opening SQLite; a busy lock returns a dedicated exit code without mutating state.

- [ ] **Step 4: Run focused and full tests with coverage; expect PASS and no warnings.**
- [ ] **Step 5: Commit with `git commit -m "feat: orchestrate daily arrival notifications"`.**

### Task 8: Windows Deployment, Documentation, and End-to-End Fixture

**Files:**
- Create: `scripts/initialize.ps1`
- Create: `scripts/run.ps1`
- Create: `scripts/install-task.ps1`
- Create: `README.md`
- Create: `tests/test_end_to_end.py`
- Create: `tests/fixtures/saihe/*.json`
- Modify: `config.example.yaml`

**Interfaces:**
- Consumes: console commands `arrival-notification init` and `arrival-notification run`.
- Produces: idempotent Windows environment initialization, execution, and scheduled-task installation.

- [ ] **Step 1: Write a failing end-to-end test using fake adapters**

```python
def test_complete_run_keeps_counts_consistent(harness):
    harness.seed_initial_orders(["A", "B"])
    harness.saihe.orders = [ready_order("A", "Alice"), not_ready_order("B", "Bob")]
    summary = harness.run(date(2026, 8, 4))
    assert summary.ready_orders == 1
    assert harness.base.pending_codes() == ["A"]
    assert summary.notifications.total_reminders == 1
    assert summary.notifications.succeeded == 1
    assert harness.group.last_card["total_reminders"] == 1
```

- [ ] **Step 2: Run `python -m pytest tests/test_end_to_end.py -v`; expect failure until deployment-facing app factory and fixtures exist.**
- [ ] **Step 3: Add idempotent PowerShell scripts and operator documentation**

```powershell
# scripts/run.ps1
$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
& "$ProjectRoot\.venv\Scripts\python.exe" -m arrival_notification.cli run --project-dir $ProjectRoot
exit $LASTEXITCODE
```

```powershell
# scripts/install-task.ps1 (core action)
$Action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$PSScriptRoot\run.ps1`""
$Trigger = New-ScheduledTaskTrigger -Daily -At $At
Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Force | Out-Null
```

`initialize.ps1` creates `.venv`, installs the package, copies missing example configs without overwriting real ones, runs `init`, and prints required Feishu scopes when CLI returns `missing_scopes`. `README.md` documents API Key header configuration, lark-cli bot setup, optional browser login/status verification, mapping maintenance, owner permission, dry run, scheduling, backups, logs, and recovery.

- [ ] **Step 4: Run `python -m pytest -q --cov=arrival_notification --cov-report=term-missing`; expect all tests PASS.**
- [ ] **Step 5: Run `python -m arrival_notification.cli --help`, PowerShell syntax validation for all scripts, and a fake-adapter dry run; expect zero exit codes.**
- [ ] **Step 6: Commit with `git commit -m "docs: add windows deployment workflow"`.**

### Task 9: Final Verification

**Files:**
- Modify only files required by failures found during verification.

**Interfaces:**
- Verifies every interface and constraint above without live mutation of production Feishu or Saihe data.

- [ ] **Step 1: Run `python -m pytest -q`; expect all tests PASS with no warnings.**
- [ ] **Step 2: Run `python -m pytest -q --cov=arrival_notification --cov-report=term-missing`; inspect uncovered error branches and add focused tests before any fixes.**
- [ ] **Step 3: Run `python -m compileall -q src`; expect exit code 0.**
- [ ] **Step 4: Run `git diff --check`; expect no whitespace errors.**
- [ ] **Step 5: Inspect `.env.example`, `config.example.yaml`, logs in tests, and `git grep` output to confirm no real secret other than the approved owner open_id is committed.**
- [ ] **Step 6: Commit any verification fixes with `git commit -m "test: verify arrival notification workflow"`; skip the commit when no files changed.**
