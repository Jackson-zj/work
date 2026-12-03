# Inventory Alert Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a daily Python job that reads Amazon sales targets from a Kingsoft-exported workbook, queries Saihe Listing inventory, evaluates two-month stock coverage, and sends deduplicated Feishu alerts.

**Architecture:** The sales plan is the driving dataset. Focused adapters normalize the workbook and Saihe API into typed domain records; a pure alert engine validates, matches, deduplicates, and calculates shortages; SQLite persists alert fingerprints; an orchestrator sends Feishu notifications and records each run.

**Tech Stack:** Python 3.11+, `httpx`, `openpyxl`, `python-dotenv`, standard-library `sqlite3`, `pytest`, `pytest-httpx`, Windows Task Scheduler or cron.

## Global Constraints

- Saihe base URL is `https://erpopenplatform.irobotbox.com` and customer ID is `1536`.
- Never commit or log ClientID, ClientSecret, access tokens, or the Feishu webhook.
- The support-stock formula is `availableInventory + delivering + purchasing`.
- A missing current- or next-month target is a data error; it must never be treated as zero.
- Match plan and Listing records by `(asin, clientSKU)`.
- Duplicate plan keys are accepted only when all August–December targets match after numeric normalization.
- Multiple API records for the same match key are an error in version one and must not be summed.
- Implement with test-driven development and commit after every task.

---

## File Map

- `pyproject.toml`: packaging, dependencies, pytest configuration, and CLI entry point.
- `.gitignore`: secrets, runtime database, caches, logs, and exported workbooks.
- `.env.example`: non-secret configuration contract.
- `app/models.py`: immutable domain records and alert result types.
- `app/config.py`: environment loading and validation.
- `app/normalizer.py`: text, number, SKU, ASIN, and month normalization.
- `app/kingsoft_reader.py`: `.xlsx` adapter and duplicate-plan validation.
- `app/saihe_client.py`: authentication plus ASIN-batched, paginated Listing reads.
- `app/alert_engine.py`: pure matching, validation, and stock calculation.
- `app/state_store.py`: SQLite alert and run state.
- `app/notifier.py`: Feishu message formatting and webhook client.
- `app/main.py`: orchestration and process exit status.
- `tests/`: focused unit and adapter tests matching the modules above.

### Task 1: Project foundation, domain models, and secure configuration

**Files:**
- Create: `pyproject.toml`
- Create: `.gitignore`
- Create: `.env.example`
- Create: `app/__init__.py`
- Create: `app/models.py`
- Create: `app/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces: `Settings.from_env() -> Settings`
- Produces: `ProductKey`, `SalesPlan`, `ListingStock`, `InventoryEvaluation`, `DataIssue`

- [ ] **Step 1: Write failing configuration tests**

```python
def test_settings_requires_secrets(monkeypatch):
    from app.config import ConfigurationError, Settings
    monkeypatch.delenv("SAIHE_CLIENT_SECRET", raising=False)
    with pytest.raises(ConfigurationError, match="SAIHE_CLIENT_SECRET"):
        Settings.from_env()

def test_settings_loads_customer_and_schedule(valid_env):
    from app.config import Settings
    value = Settings.from_env()
    assert value.saihe_customer_id == 1536
    assert value.timezone == "Asia/Shanghai"
```

- [ ] **Step 2: Run the focused tests and verify failure**

Run: `python -m pytest tests/test_config.py -v`  
Expected: FAIL because `app.config` does not exist.

- [ ] **Step 3: Add package metadata and safe repository defaults**

```toml
[project]
name = "inventory-alert"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = ["httpx>=0.27,<1", "openpyxl>=3.1,<4", "python-dotenv>=1,<2"]

[project.optional-dependencies]
test = ["pytest>=8,<9", "pytest-httpx>=0.30,<1"]

[project.scripts]
inventory-alert = "app.main:cli"

[tool.pytest.ini_options]
testpaths = ["tests"]
```

`.gitignore` must include `.env`, `data/*.db`, `logs/`, `*.xlsx`, `__pycache__/`, and `.pytest_cache/`. `.env.example` must contain variable names with blank secret values.

- [ ] **Step 4: Implement frozen domain dataclasses and Settings**

```python
@dataclass(frozen=True, slots=True)
class ProductKey:
    asin: str
    client_sku: str

@dataclass(frozen=True, slots=True)
class SalesPlan:
    key: ProductKey
    operator: str
    product_name: str
    monthly_targets: Mapping[str, Decimal]
    source_rows: tuple[int, ...]

@dataclass(frozen=True, slots=True)
class ListingStock:
    key: ProductKey
    listing_id: int
    order_source_id: int
    order_source_name: str
    available_inventory: Decimal
    delivering: Decimal
    purchasing: Decimal
```

`Settings.from_env()` must call `load_dotenv()`, strip the base URL, parse customer ID as `int`, validate all required values, and never include secrets in `repr`.

- [ ] **Step 5: Run tests and commit**

Run: `python -m pytest tests/test_config.py -v`  
Expected: PASS.  
Commit: `git add pyproject.toml .gitignore .env.example app tests/test_config.py && git commit -m "chore: establish inventory alert domain"`

### Task 2: Normalization and Kingsoft workbook adapter

**Files:**
- Create: `app/normalizer.py`
- Create: `app/kingsoft_reader.py`
- Test: `tests/test_normalizer.py`
- Test: `tests/test_kingsoft_reader.py`

**Interfaces:**
- Consumes: `SalesPlan`, `ProductKey`
- Produces: `normalize_decimal(value) -> Decimal`, `normalize_month_header(value) -> str | None`
- Produces: `KingsoftWorkbookReader.load_sales_plan(path: Path) -> tuple[list[SalesPlan], list[DataIssue]]`

- [ ] **Step 1: Write failing normalization and workbook tests**

```python
@pytest.mark.parametrize(("raw", "expected"), [(1200, Decimal("1200")), (" 1200 ", Decimal("1200")), (11242.5, Decimal("11242.5"))])
def test_normalize_decimal(raw, expected):
    assert normalize_decimal(raw) == expected

def test_duplicate_equal_rows_collapse(workbook_factory):
    path = workbook_factory([
        ["WD0000008", "B0192VWSSY", "沈涛", "48片叠叠高", 20986, 13491, 11242.5, 13491, 13491],
        [" WD0000008 ", "b0192vwssy", "沈涛", "48片叠叠高", "20986", 13491, 11242.5, 13491, 13491],
    ])
    plans, issues = KingsoftWorkbookReader().load_sales_plan(path)
    assert len(plans) == 1
    assert plans[0].source_rows == (3, 4)
    assert issues == []

def test_duplicate_conflicting_rows_are_issue(workbook_factory):
    path = workbook_factory_with_conflict(month="2026.8", left=20986, right=21000)
    plans, issues = KingsoftWorkbookReader().load_sales_plan(path)
    assert plans == []
    assert issues[0].code == "PLAN_CONFLICT"
```

- [ ] **Step 2: Run tests and verify failure**

Run: `python -m pytest tests/test_normalizer.py tests/test_kingsoft_reader.py -v`  
Expected: FAIL because reader and normalizers do not exist.

- [ ] **Step 3: Implement strict normalizers**

`normalize_decimal` must reject booleans, blank cells, NaN, infinity, and negative values. Normalize ASIN to uppercase, client SKU by trimming only, and headers matching `YYYY.M`, `YYYY.MM`, `YYYY-M`, or date/datetime values into `YYYY-MM`.

- [ ] **Step 4: Implement workbook header discovery and duplicate policy**

The reader must discover columns by header text (`自定义SKU`, `ASIN`, `运营`, `产品中文名称`) and month value, rather than fixed Excel indexes. It must collect the target months `2026-08` through `2026-12`, retain source row numbers, and emit `DataIssue` objects for missing keys, invalid targets, and conflicting duplicates.

- [ ] **Step 5: Run tests and commit**

Run: `python -m pytest tests/test_normalizer.py tests/test_kingsoft_reader.py -v`  
Expected: PASS.  
Commit: `git add app/normalizer.py app/kingsoft_reader.py tests && git commit -m "feat: read and validate sales plans"`

### Task 3: Saihe authentication and Listing queries

**Files:**
- Create: `app/saihe_client.py`
- Test: `tests/test_saihe_client.py`

**Interfaces:**
- Consumes: `Settings`, `ProductKey`, `ListingStock`
- Produces: `SaiheClient.get_listing_stock(asins: Collection[str]) -> list[ListingStock]`

- [ ] **Step 1: Write failing HTTP contract tests**

```python
def test_auth_and_listing_request(httpx_mock, settings):
    httpx_mock.add_response(url=f"{settings.saihe_base_url}/api/Authorize/Auth/GetToken", json={"status": "success", "token": "token-1"})
    httpx_mock.add_response(url=f"{settings.saihe_base_url}/api/Listing/AmazonProductBase/GetAmazonBaseInformationList", json=listing_page(record_count=1))
    rows = SaiheClient(settings).get_listing_stock(["B0192VWSSY"])
    assert rows[0].key == ProductKey("B0192VWSSY", "WD0000008")
    listing_request = httpx_mock.get_requests()[1]
    assert listing_request.json()["input"]["asins"] == ["B0192VWSSY"]

def test_unauthorized_refreshes_token_once(httpx_mock, settings):
    add_token_response(httpx_mock, "old")
    add_unauthorized_listing_response(httpx_mock)
    add_token_response(httpx_mock, "new")
    add_successful_listing_response(httpx_mock)
    SaiheClient(settings).get_listing_stock(["B0192VWSSY"])
    assert count_token_requests(httpx_mock) == 2
```

- [ ] **Step 2: Run the test and verify failure**

Run: `python -m pytest tests/test_saihe_client.py -v`  
Expected: FAIL because `SaiheClient` does not exist.

- [ ] **Step 3: Implement authentication without secret logging**

POST JSON `{customerId, clientId, clientSecret}` to `/api/Authorize/Auth/GetToken`. Require `status == "success"` and a nonblank `token`; raise `SaiheApiError` with only status code, endpoint name, and sanitized API message.

- [ ] **Step 4: Implement ASIN batching, pagination, and one auth retry**

Send batches of at most 200 ASINs. Request `pageIndex` from 1 and `pageSize` 200, continuing until collected records reach `recordCount` or a page is empty. Convert numeric inventory values using `normalize_decimal`. On HTTP 401 or response status `unauthorized`, clear the cached token and retry the failed request exactly once.

- [ ] **Step 5: Run tests and commit**

Run: `python -m pytest tests/test_saihe_client.py -v`  
Expected: PASS.  
Commit: `git add app/saihe_client.py tests/test_saihe_client.py && git commit -m "feat: query saihe amazon inventory"`

### Task 4: Pure inventory evaluation engine

**Files:**
- Create: `app/alert_engine.py`
- Test: `tests/test_alert_engine.py`

**Interfaces:**
- Consumes: `SalesPlan`, `ListingStock`, `year_month`
- Produces: `evaluate_inventory(plans, listings, current_month) -> tuple[list[InventoryEvaluation], list[DataIssue]]`

- [ ] **Step 1: Write failing rule tests**

```python
def test_support_stock_includes_all_three_buckets(plan):
    listing = stock(available=100, delivering=40, purchasing=10)
    result, issues = evaluate_inventory([plan(targets={"2026-08": 80, "2026-09": 90})], [listing], "2026-08")
    assert issues == []
    assert result[0].support_stock == Decimal("150")
    assert result[0].shortage == Decimal("20")

def test_equal_stock_is_not_shortage(plan):
    result, _ = evaluate_inventory([plan(targets={"2026-08": 80, "2026-09": 70})], [stock(available=150)], "2026-08")
    assert result[0].is_shortage is False

def test_missing_next_month_is_issue(plan):
    result, issues = evaluate_inventory([plan(targets={"2026-12": 100})], [stock(available=10)], "2026-12")
    assert result == []
    assert issues[0].code == "MISSING_MONTH_TARGET"

def test_multiple_listing_matches_are_issue(plan):
    result, issues = evaluate_inventory([plan], [stock(listing_id=1), stock(listing_id=2)], "2026-08")
    assert result == []
    assert issues[0].code == "MULTIPLE_LISTINGS"
```

- [ ] **Step 2: Run tests and verify failure**

Run: `python -m pytest tests/test_alert_engine.py -v`  
Expected: FAIL because evaluator does not exist.

- [ ] **Step 3: Implement keyed matching and month arithmetic**

Index Listing results by `ProductKey`. Compute the next month with calendar arithmetic, including December-to-January rollover. Emit issues for no Listing, multiple Listings, or missing month targets.

- [ ] **Step 4: Implement calculation and evaluation output**

```python
support_stock = listing.available_inventory + listing.delivering + listing.purchasing
required_stock = current_target + next_target
shortage = max(Decimal("0"), required_stock - support_stock)
```

Populate `InventoryEvaluation` with each component so the notification never has to recalculate business rules.

- [ ] **Step 5: Run tests and commit**

Run: `python -m pytest tests/test_alert_engine.py -v`  
Expected: PASS.  
Commit: `git add app/alert_engine.py tests/test_alert_engine.py && git commit -m "feat: evaluate two month inventory coverage"`

### Task 5: SQLite alert-state transitions

**Files:**
- Create: `app/state_store.py`
- Test: `tests/test_state_store.py`

**Interfaces:**
- Produces: `StateStore.decide(event: AlertEvent) -> NotificationDecision`
- Produces: `StateStore.mark_sent(event, sent_at) -> None`
- Produces: `StateStore.start_run()` and `StateStore.finish_run(...)`

- [ ] **Step 1: Write failing transition tests**

```python
def test_new_shortage_sends(store):
    assert store.decide(shortage_event(amount=10)).action == "OPEN"

def test_same_or_smaller_shortage_is_suppressed(store):
    store.mark_sent(shortage_event(amount=10), NOW)
    assert store.decide(shortage_event(amount=10)).action == "SUPPRESS"
    assert store.decide(shortage_event(amount=9)).action == "SUPPRESS"

def test_larger_shortage_resends_and_recovery_closes(store):
    store.mark_sent(shortage_event(amount=10), NOW)
    assert store.decide(shortage_event(amount=11)).action == "UPDATE"
    assert store.decide(resolved_event()).action == "RESOLVE"
```

- [ ] **Step 2: Run tests and verify failure**

Run: `python -m pytest tests/test_state_store.py -v`  
Expected: FAIL because store does not exist.

- [ ] **Step 3: Implement schema and deterministic fingerprints**

Create tables `alert_state` and `task_run` using `CREATE TABLE IF NOT EXISTS`. Use `(alert_type, asin, client_sku)` as the primary key. Hash canonical JSON with sorted keys and decimal values serialized as strings for issue fingerprints.

- [ ] **Step 4: Implement state transitions in transactions**

Shortages notify on open and strictly larger shortage only; issues notify on new or changed fingerprint; both notify on resolution. Update state only after the caller confirms successful notification, so a failed Feishu call is retried next run.

- [ ] **Step 5: Run tests and commit**

Run: `python -m pytest tests/test_state_store.py -v`  
Expected: PASS.  
Commit: `git add app/state_store.py tests/test_state_store.py && git commit -m "feat: persist alert notification state"`

### Task 6: Feishu notifications

**Files:**
- Create: `app/notifier.py`
- Test: `tests/test_notifier.py`

**Interfaces:**
- Consumes: `InventoryEvaluation`, `DataIssue`, `NotificationDecision`
- Produces: `FeishuNotifier.send_inventory(...)`, `send_issue(...)`, `send_task_failure(...)`

- [ ] **Step 1: Write failing formatting and webhook tests**

```python
def test_shortage_message_contains_formula_components(evaluation):
    text = format_inventory_message(evaluation, action="OPEN")
    assert "可用库存：10,000" in text
    assert "运输途中：8,000" in text
    assert "采购中：5,000" in text
    assert "预计缺口：11,477" in text

def test_webhook_failure_raises_sanitized_error(httpx_mock, settings):
    httpx_mock.add_response(url=settings.feishu_webhook_url, status_code=500, text="failure")
    with pytest.raises(NotificationError) as error:
        FeishuNotifier(settings).send_text("message")
    assert settings.feishu_webhook_url not in str(error.value)
```

- [ ] **Step 2: Run tests and verify failure**

Run: `python -m pytest tests/test_notifier.py -v`  
Expected: FAIL because notifier does not exist.

- [ ] **Step 3: Implement deterministic Chinese message formatting**

Format quantities with comma separators and no unnecessary trailing zeros. Inventory alerts include product, ASIN, custom SKU, operator, both target months, three inventory buckets, support stock, and shortage. Issue alerts include issue code, source rows, conflicting monthly values or Listing identifiers, and the explicit result “已跳过库存预警计算”.

- [ ] **Step 4: Implement Feishu webhook client**

POST `{"msg_type": "text", "content": {"text": message}}`; require HTTP success plus response `StatusCode == 0` or `code == 0`. Raise a sanitized `NotificationError` otherwise.

- [ ] **Step 5: Run tests and commit**

Run: `python -m pytest tests/test_notifier.py -v`  
Expected: PASS.  
Commit: `git add app/notifier.py tests/test_notifier.py && git commit -m "feat: send feishu inventory notifications"`

### Task 7: Orchestration, integration tests, and operations guide

**Files:**
- Create: `app/main.py`
- Create: `tests/test_main.py`
- Create: `README.md`
- Create: `scripts/run_inventory_alert.ps1`

**Interfaces:**
- Consumes: every prior module
- Produces: `run(settings: Settings, now: datetime) -> RunSummary`
- Produces: `cli() -> int`

- [ ] **Step 1: Write failing end-to-end orchestration tests**

```python
def test_run_sends_only_new_shortages(fake_reader, fake_saihe, fake_notifier, temp_store, settings):
    first = run(settings, NOW, reader=fake_reader, saihe=fake_saihe, notifier=fake_notifier, store=temp_store)
    second = run(settings, NOW_PLUS_ONE_DAY, reader=fake_reader, saihe=fake_saihe, notifier=fake_notifier, store=temp_store)
    assert first.notifications_sent == 1
    assert second.notifications_sent == 0

def test_source_failure_sends_task_failure_and_returns_failed_summary(...):
    fake_reader.raise_on_load(SourceReadError("workbook unavailable"))
    summary = run(settings, NOW, reader=fake_reader, saihe=fake_saihe, notifier=fake_notifier, store=temp_store)
    assert summary.succeeded is False
    assert fake_notifier.task_failures == 1
```

- [ ] **Step 2: Run tests and verify failure**

Run: `python -m pytest tests/test_main.py -v`  
Expected: FAIL because orchestrator does not exist.

- [ ] **Step 3: Implement orchestration and exit codes**

Execute read → query → evaluate → decide → notify → persist in that order. Mark an alert sent only after Feishu succeeds. Catch task-level errors at the outer boundary, attempt a task-failure message, finish the run record, and return exit code 1. Return 0 only when the task completes.

- [ ] **Step 4: Add secure PowerShell runner and runbook**

The runner must resolve the repository directory, activate `.venv`, invoke `python -m app.main`, and return the same exit code. README must document venv creation, dependency installation, `.env` configuration, exported workbook placement, a dry test command, Windows Task Scheduler setup for 09:00 Asia/Shanghai, database backup, log location, and secret rotation.

- [ ] **Step 5: Run the full verification suite**

Run: `python -m pytest -v`  
Expected: all tests PASS.  
Run: `python -m compileall app`  
Expected: successful compilation with exit code 0.  
Run: `git diff --check`  
Expected: no output and exit code 0.

- [ ] **Step 6: Commit the completed runnable module**

Commit: `git add app tests scripts README.md pyproject.toml .env.example .gitignore && git commit -m "feat: deliver scheduled inventory alert job"`

### Task 8: Seven-day pilot checklist

**Files:**
- Create: `docs/pilot-checklist.md`

**Interfaces:**
- Consumes: operational output from the runnable job
- Produces: a signed-off pilot record; no application API changes

- [ ] **Step 1: Add the concrete daily checklist**

The checklist must record date, source row count, duplicate count, API Listing count, data issues, new/updated/resolved alerts, Feishu delivery status, three manually sampled formulas, operator sign-off, and incident notes for each of seven days.

- [ ] **Step 2: Verify documentation and commit**

Run: `rg -n "源数据|重复|Listing|数据异常|新增|解除|飞书|人工抽查|签字" docs/pilot-checklist.md`  
Expected: every required pilot field is present.  
Commit: `git add docs/pilot-checklist.md && git commit -m "docs: add seven day pilot checklist"`

## Plan Self-Review Result

- Every design requirement maps to Tasks 1–8.
- Secret values are intentionally absent; only environment variable names are specified.
- Domain signatures and field names are consistent across adapters, engine, state, notifier, and orchestrator.
- Version one retains the agreed `.xlsx` fallback and does not introduce a UI, automatic purchasing, or multi-Listing aggregation.
