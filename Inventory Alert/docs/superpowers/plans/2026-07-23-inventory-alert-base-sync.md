# Inventory Alert Base Sync Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the full-snapshot Feishu Sheet publisher with ASIN-keyed Feishu Base synchronization that preserves processing fields and uses enabled Base workflows for immediate completion timestamps.

**Architecture:** Keep inventory evaluation and notification orchestration in `app/main.py`, add a pure planner in `app/inventory_sync.py`, and isolate Base v3 HTTP operations in `app/feishu_base.py`. Persist only stable Base resource identifiers in SQLite; rebuild the desired record mutations from current inventory and live Base records on every run.

**Tech Stack:** Python 3.11, `httpx`, SQLite, `pytest`, Feishu Base v3 OpenAPI.

## Global Constraints

- The Base file name is `库存预警汇总（多维表格）`.
- The Base data table name is exactly `库存预警`.
- ASIN matching strips surrounding whitespace and compares uppercase values.
- Status options are exactly `待处理` and `已完成`.
- `运营` is a single-value Base user field populated with a uniquely resolved Feishu `open_id`.
- Blank, missing, or ambiguous operator names abort before any Base record mutation.
- Base datetime values use `Asia/Shanghai` and `YYYY-MM-DD HH:mm:ss`.
- Existing ordinary Feishu Sheet resources and their SQLite metadata remain untouched.
- Batch create, update, and delete requests contain at most 200 records.
- Duplicate non-empty ASIN values abort before any record mutation.
- Create/update batches complete before stale-record deletion begins.

---

## File Structure

- Create `app/inventory_sync.py`: pure field conversion, ASIN validation, and create/update/delete planning.
- Create `app/feishu_directory.py`: application-identity department/user traversal and unique operator-name resolution.
- Create `app/feishu_base.py`: Base discovery/creation, schema validation, record paging and mutation, workflow lifecycle, and sanitized HTTP errors.
- Create `tests/test_inventory_sync.py`: unit tests for all merge semantics.
- Create `tests/test_feishu_directory.py`: directory pagination, de-duplication, and resolution failures.
- Create `tests/test_feishu_base.py`: HTTP contract tests using `httpx.MockTransport`.
- Modify `app/state_store.py`: persist Base metadata separately from legacy Sheet metadata.
- Modify `tests/test_state_store.py`: Base metadata round-trip coverage.
- Modify `app/main.py`: replace Sheet snapshot publishing with Base workflow validation and incremental synchronization.
- Modify `tests/test_main.py`: integration behavior and failure ordering.
- Modify `README.md`: Base permissions, migration, initialization, and operational checks.

---

### Task 1: Resolve Operator Names to Feishu Users

**Files:**
- Create: `app/feishu_directory.py`
- Create: `tests/test_feishu_directory.py`

**Interfaces:**
- Consumes: `Settings`, optional `httpx.BaseTransport`, and `set[str]` operator names.
- Produces: `FeishuDirectoryClient.resolve_operator_ids(names) -> dict[str, str]`.
- Raises: `OperatorResolutionError` for a blank, missing, or ambiguous name.

- [ ] **Step 1: Write failing directory-resolution tests**

```python
# tests/test_feishu_directory.py
import httpx
import pytest

from app.config import Settings


def settings(tmp_path):
    return Settings(
        "https://example.test", 1536, "id", "secret",
        "https://example.test/hook", "cli_test", "app-secret", "folder-token",
        sales_plan_file_path=tmp_path / "plan.xlsx",
        state_db_path=tmp_path / "state.db",
    )


def test_resolves_unique_names_across_department_pages_and_deduplicates_membership(tmp_path):
    from app.feishu_directory import FeishuDirectoryClient

    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={
                "code": 0, "tenant_access_token": "token", "expire": 7200,
            })
        if request.url.path.endswith("/departments/0/children"):
            return httpx.Response(200, json={"code": 0, "data": {
                "items": [{"open_department_id": "od-sales"}],
                "has_more": False,
            }})
        if request.url.path.endswith("/departments/od-sales/children"):
            return httpx.Response(200, json={"code": 0, "data": {
                "items": [], "has_more": False,
            }})
        department_id = request.url.params["department_id"]
        users = (
            [{"name": "张三", "user_id": "ou-zhang",
              "status": {"is_resigned": False, "is_activated": True}}]
            if department_id in {"0", "od-sales"} else []
        )
        return httpx.Response(200, json={"code": 0, "data": {
            "items": users, "has_more": False,
        }})

    result = FeishuDirectoryClient(
        settings(tmp_path), httpx.MockTransport(handler)
    ).resolve_operator_ids({"张三"})

    assert result == {"张三": "ou-zhang"}
    assert any(
        request.url.path.endswith("/contact/v3/users/find_by_department")
        and request.url.params["user_id_type"] == "open_id"
        for request in requests
    )


@pytest.mark.parametrize("names, users, message", [
    ({" "}, [], "blank operator name"),
    ({"李四"}, [], "operator not found: 李四"),
    (
        {"张三"},
        [
            {"name": "张三", "user_id": "ou-one", "status": {"is_activated": True}},
            {"name": "张三", "user_id": "ou-two", "status": {"is_activated": True}},
        ],
        "operator is ambiguous: 张三",
    ),
])
def test_rejects_blank_missing_and_ambiguous_names(tmp_path, names, users, message):
    from app.feishu_directory import FeishuDirectoryClient, OperatorResolutionError

    def handler(request):
        if request.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={
                "code": 0, "tenant_access_token": "token", "expire": 7200,
            })
        if "/departments/" in request.url.path:
            return httpx.Response(200, json={"code": 0, "data": {
                "items": [], "has_more": False,
            }})
        return httpx.Response(200, json={"code": 0, "data": {
            "items": users, "has_more": False,
        }})

    with pytest.raises(OperatorResolutionError, match=message):
        FeishuDirectoryClient(
            settings(tmp_path), httpx.MockTransport(handler)
        ).resolve_operator_ids(names)
```

- [ ] **Step 2: Run directory tests and verify RED**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_feishu_directory.py -v -p no:cacheprovider
```

Expected: collection fails with `ModuleNotFoundError: No module named 'app.feishu_directory'`.

- [ ] **Step 3: Implement application-identity directory traversal**

```python
# app/feishu_directory.py
from __future__ import annotations

from collections import defaultdict, deque
import time

import httpx

from app.config import Settings


class OperatorResolutionError(ValueError):
    pass


class FeishuDirectoryError(RuntimeError):
    pass


class FeishuDirectoryClient:
    _BASE_URL = "https://open.feishu.cn/open-apis"
    _PAGE_SIZE = 50

    def __init__(self, settings: Settings, transport=None) -> None:
        self._app_id = settings.feishu_app_id
        self._app_secret = settings.feishu_app_secret
        self._client = httpx.Client(transport=transport, timeout=15)
        self._tenant_token = None
        self._tenant_token_expires_at = 0.0

    def resolve_operator_ids(self, names: set[str]) -> dict[str, str]:
        normalized = {name.strip() for name in names}
        if "" in normalized:
            raise OperatorResolutionError("blank operator name")
        wanted = normalized
        if not wanted:
            return {}
        matches: dict[str, set[str]] = defaultdict(set)
        departments = deque(["0"])
        seen_departments: set[str] = set()
        seen_users: set[str] = set()
        while departments:
            department_id = departments.popleft()
            if department_id in seen_departments:
                continue
            seen_departments.add(department_id)
            for user in self._department_users(department_id):
                user_id = str(user.get("user_id", ""))
                status = user.get("status") or {}
                active = bool(status.get("is_activated", True))
                resigned = bool(status.get("is_resigned", False))
                if not user_id or user_id in seen_users or not active or resigned:
                    continue
                seen_users.add(user_id)
                name = str(user.get("name", "")).strip()
                if name in wanted:
                    matches[name].add(user_id)
            departments.extend(self._child_department_ids(department_id))
        result: dict[str, str] = {}
        for name in sorted(wanted):
            candidates = matches.get(name, set())
            if not candidates:
                raise OperatorResolutionError(f"operator not found: {name}")
            if len(candidates) != 1:
                raise OperatorResolutionError(f"operator is ambiguous: {name}")
            result[name] = next(iter(candidates))
        return result

    def _child_department_ids(self, department_id: str) -> list[str]:
        path = f"/contact/v3/departments/{department_id}/children"
        return [
            str(item["open_department_id"])
            for item in self._paged_get(path, {
                "department_id_type": "open_department_id",
                "page_size": self._PAGE_SIZE,
            })
        ]

    def _department_users(self, department_id: str) -> list[dict]:
        return self._paged_get("/contact/v3/users/find_by_department", {
            "department_id": department_id,
            "department_id_type": "open_department_id",
            "user_id_type": "open_id",
            "page_size": self._PAGE_SIZE,
        })

    def _paged_get(self, path: str, params: dict) -> list[dict]:
        items: list[dict] = []
        page_token = None
        while True:
            query = dict(params)
            if page_token:
                query["page_token"] = page_token
            data = self._request("GET", path, params=query).get("data", {})
            items.extend(data.get("items", []))
            if not data.get("has_more"):
                return items
            page_token = str(data["page_token"])

    def _get_tenant_token(self) -> str:
        now = time.monotonic()
        if self._tenant_token and now < self._tenant_token_expires_at:
            return self._tenant_token
        try:
            response = self._client.post(
                f"{self._BASE_URL}/auth/v3/tenant_access_token/internal",
                json={"app_id": self._app_id, "app_secret": self._app_secret},
            )
            response.raise_for_status()
            payload = response.json()
            if payload.get("code") != 0:
                raise FeishuDirectoryError("Feishu authentication was rejected")
            self._tenant_token = str(payload["tenant_access_token"])
            self._tenant_token_expires_at = (
                now + max(0, int(payload.get("expire", 7200)) - 60)
            )
            return self._tenant_token
        except FeishuDirectoryError:
            raise
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise FeishuDirectoryError("Feishu authentication failed") from None

    def _request(self, method: str, path: str, **kwargs) -> dict:
        try:
            response = self._client.request(
                method,
                f"{self._BASE_URL}{path}",
                headers={"Authorization": f"Bearer {self._get_tenant_token()}"},
                **kwargs,
            )
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError):
            raise FeishuDirectoryError("Feishu directory request failed") from None
        if payload.get("code") != 0:
            raise FeishuDirectoryError("Feishu directory request was rejected")
        return payload
```

- [ ] **Step 4: Run directory tests and verify GREEN**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_feishu_directory.py -v -p no:cacheprovider
```

Expected: all directory tests pass.

- [ ] **Step 5: Commit directory resolution**

```powershell
git add app/feishu_directory.py tests/test_feishu_directory.py
git commit -m "feat: resolve inventory operators to Feishu users"
```

---

### Task 2: Pure ASIN Sync Planner

**Files:**
- Create: `app/inventory_sync.py`
- Create: `tests/test_inventory_sync.py`

**Interfaces:**
- Consumes: `list[InventoryEvaluation]`, live `RemoteAlertRecord` values, and a timezone-aware `datetime`.
- Produces: `plan_inventory_sync(evaluations, remote_records, now, operator_ids) -> InventorySyncPlan`.
- Produces: `build_inventory_fields(evaluation, operator_ids) -> dict[str, SheetCell]`.

- [ ] **Step 1: Write failing tests for new, matching, stale, reappearing, blank-start, and duplicate ASIN behavior**

```python
# tests/test_inventory_sync.py
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.models import InventoryEvaluation, ListingStock, ProductKey, SalesPlan


NOW = datetime(2026, 8, 1, 1, 2, 3, tzinfo=UTC)


def evaluation(asin: str = "B001", shortage: str = "80") -> InventoryEvaluation:
    plan = SalesPlan(
        ProductKey(asin, "PLAN"),
        "张三",
        "商品",
        {"2026-08": Decimal("100"), "2026-09": Decimal("60")},
        (3,),
    )
    listing = ListingStock(
        ProductKey(asin, "API-SKU"),
        1,
        9,
        "Amazon-US",
        Decimal("50"),
        Decimal("20"),
        Decimal("10"),
    )
    return InventoryEvaluation(
        plan,
        listing,
        "2026-08",
        "2026-09",
        Decimal("100"),
        Decimal("60"),
        Decimal("160"),
        Decimal("80"),
        Decimal(shortage),
    )


def test_new_asin_initializes_processing_fields():
    from app.inventory_sync import plan_inventory_sync

    plan = plan_inventory_sync([evaluation()], [], NOW, {"张三": "ou-zhang"})

    assert plan.updates == ()
    assert plan.delete_record_ids == ()
    assert plan.creates[0]["ASIN"] == "B001"
    assert plan.creates[0]["处理状态"] == "待处理"
    assert plan.creates[0]["运营"] == [{"id": "ou-zhang"}]
    assert plan.creates[0]["开始预警时间"] == "2026-08-01 09:02:03"
    assert plan.creates[0]["处理完成时间"] is None


def test_matching_asin_updates_business_fields_but_preserves_process_fields():
    from app.inventory_sync import RemoteAlertRecord, plan_inventory_sync

    remote = RemoteAlertRecord("rec1", {
        "ASIN": " b001 ",
        "预计缺口": 10,
        "处理状态": "已完成",
        "开始预警时间": "2026-07-20 08:00:00",
        "处理完成时间": "2026-07-21 12:00:00",
    })

    plan = plan_inventory_sync(
        [evaluation()], [remote], NOW, {"张三": "ou-zhang"},
    )

    assert plan.creates == ()
    assert plan.delete_record_ids == ()
    record_id, fields = plan.updates[0]
    assert record_id == "rec1"
    assert fields["预计缺口"] == 80
    assert "处理状态" not in fields
    assert "开始预警时间" not in fields
    assert "处理完成时间" not in fields


def test_blank_start_time_is_filled_without_touching_other_process_fields():
    from app.inventory_sync import RemoteAlertRecord, plan_inventory_sync

    remote = RemoteAlertRecord("rec1", {
        "ASIN": "B001",
        "处理状态": "已完成",
        "开始预警时间": None,
        "处理完成时间": "2026-07-21 12:00:00",
    })

    fields = plan_inventory_sync(
        [evaluation()], [remote], NOW, {"张三": "ou-zhang"},
    ).updates[0][1]

    assert fields["开始预警时间"] == "2026-08-01 09:02:03"
    assert "处理状态" not in fields
    assert "处理完成时间" not in fields


def test_unmatched_and_blank_remote_asins_are_deleted():
    from app.inventory_sync import RemoteAlertRecord, plan_inventory_sync

    remote = [
        RemoteAlertRecord("keep", {"ASIN": "B001"}),
        RemoteAlertRecord("stale", {"ASIN": "B002"}),
        RemoteAlertRecord("blank", {"ASIN": ""}),
    ]

    plan = plan_inventory_sync(
        [evaluation()], remote, NOW, {"张三": "ou-zhang"},
    )

    assert plan.delete_record_ids == ("stale", "blank")


@pytest.mark.parametrize("side", ["desired", "remote"])
def test_duplicate_asin_aborts_before_a_plan_is_returned(side):
    from app.inventory_sync import DuplicateAsinError, RemoteAlertRecord, plan_inventory_sync

    evaluations = [evaluation("B001"), evaluation(" b001 ")] if side == "desired" else [evaluation()]
    remote = (
        [RemoteAlertRecord("one", {"ASIN": "B001"}), RemoteAlertRecord("two", {"ASIN": "b001"})]
        if side == "remote" else []
    )

    with pytest.raises(DuplicateAsinError, match="B001"):
        plan_inventory_sync(
            evaluations, remote, NOW, {"张三": "ou-zhang"},
        )
```

- [ ] **Step 2: Run the planner tests and verify RED**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_inventory_sync.py -v -p no:cacheprovider
```

Expected: collection fails with `ModuleNotFoundError: No module named 'app.inventory_sync'`.

- [ ] **Step 3: Implement the planner with immutable plans**

```python
# app/inventory_sync.py
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from app.models import InventoryEvaluation


SheetCell = str | int | None | list[dict[str, str]]
PROCESS_FIELDS = frozenset({"处理状态", "开始预警时间", "处理完成时间"})


class DuplicateAsinError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class RemoteAlertRecord:
    record_id: str
    fields: dict[str, SheetCell]


@dataclass(frozen=True, slots=True)
class InventorySyncPlan:
    creates: tuple[dict[str, SheetCell], ...]
    updates: tuple[tuple[str, dict[str, SheetCell]], ...]
    delete_record_ids: tuple[str, ...]


def _asin(value: object) -> str:
    return str(value or "").strip().upper()


def _integer(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def build_inventory_fields(
    value: InventoryEvaluation,
    operator_ids: dict[str, str],
) -> dict[str, SheetCell]:
    operator_name = value.plan.operator.strip()
    return {
        "商品": value.plan.product_name,
        "ASIN": _asin(value.plan.key.asin),
        "自定义 SKU": value.listing.key.client_sku,
        "运营": [{"id": operator_ids[operator_name]}],
        f"当前月计划（{value.current_month}）": _integer(value.current_target),
        f"下月计划（{value.next_month}）": _integer(value.next_target),
        "两月计划合计": _integer(value.required_stock),
        "可用库存": _integer(value.listing.available_inventory),
        "运输途中": _integer(value.listing.delivering),
        "采购中": _integer(value.listing.purchasing),
        "可支撑库存": _integer(value.support_stock),
        "预计缺口": _integer(value.shortage),
    }


def _unique_desired(
    evaluations: list[InventoryEvaluation],
    operator_ids: dict[str, str],
) -> dict[str, dict[str, SheetCell]]:
    result: dict[str, dict[str, SheetCell]] = {}
    for evaluation in evaluations:
        fields = build_inventory_fields(evaluation, operator_ids)
        asin = str(fields["ASIN"])
        if asin in result:
            raise DuplicateAsinError(f"duplicate desired ASIN: {asin}")
        result[asin] = fields
    return result


def _unique_remote(
    records: list[RemoteAlertRecord],
) -> tuple[dict[str, RemoteAlertRecord], list[str]]:
    result: dict[str, RemoteAlertRecord] = {}
    blank_ids: list[str] = []
    for record in records:
        asin = _asin(record.fields.get("ASIN"))
        if not asin:
            blank_ids.append(record.record_id)
            continue
        if asin in result:
            raise DuplicateAsinError(f"duplicate remote ASIN: {asin}")
        result[asin] = record
    return result, blank_ids


def plan_inventory_sync(
    evaluations: list[InventoryEvaluation],
    remote_records: list[RemoteAlertRecord],
    now: datetime,
    operator_ids: dict[str, str],
) -> InventorySyncPlan:
    desired = _unique_desired(evaluations, operator_ids)
    remote, blank_ids = _unique_remote(remote_records)
    timestamp = now.astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S")
    creates: list[dict[str, SheetCell]] = []
    updates: list[tuple[str, dict[str, SheetCell]]] = []

    for asin in sorted(desired):
        business_fields = desired[asin]
        existing = remote.get(asin)
        if existing is None:
            creates.append({
                **business_fields,
                "处理状态": "待处理",
                "开始预警时间": timestamp,
                "处理完成时间": None,
            })
            continue
        changed = {
            name: value
            for name, value in business_fields.items()
            if existing.fields.get(name) != value
        }
        if not existing.fields.get("开始预警时间"):
            changed["开始预警时间"] = timestamp
        if changed:
            updates.append((existing.record_id, changed))

    stale_ids = [
        record.record_id
        for asin, record in remote.items()
        if asin not in desired
    ]
    return InventorySyncPlan(
        tuple(creates),
        tuple(updates),
        tuple(stale_ids + blank_ids),
    )
```

- [ ] **Step 4: Run planner tests and verify GREEN**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_inventory_sync.py -v -p no:cacheprovider
```

Expected: all planner tests pass.

- [ ] **Step 5: Commit the planner**

```powershell
git add app/inventory_sync.py tests/test_inventory_sync.py
git commit -m "feat: plan ASIN based inventory sync"
```

---

### Task 3: Persist Base Metadata Without Touching Legacy Sheet State

**Files:**
- Modify: `app/state_store.py`
- Modify: `tests/test_state_store.py`

**Interfaces:**
- Produces: `BaseMetadata(base_token, table_id, url, field_ids, workflow_ids)`.
- Produces: `StateStore.get_base_metadata() -> BaseMetadata | None`.
- Produces: `StateStore.save_base_metadata(metadata) -> None`.

- [ ] **Step 1: Write a failing Base metadata round-trip test**

```python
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
```

- [ ] **Step 2: Run the metadata test and verify RED**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_state_store.py::test_base_metadata_round_trips_without_replacing_sheet_metadata -v -p no:cacheprovider
```

Expected: import fails because `BaseMetadata` does not exist.

- [ ] **Step 3: Add Base metadata serialization**

```python
# Add beside SheetMetadata in app/state_store.py
@dataclass(frozen=True, slots=True)
class BaseMetadata:
    base_token: str
    table_id: str
    url: str
    field_ids: tuple[tuple[str, str], ...] = ()
    workflow_ids: tuple[tuple[str, str], ...] = ()


# Add to StateStore
def get_base_metadata(self) -> BaseMetadata | None:
    with self._connect() as connection:
        row = connection.execute(
            "SELECT value FROM integration_state WHERE key=?",
            ("feishu_inventory_base",),
        ).fetchone()
    if row is None:
        return None
    value = json.loads(row[0])
    return BaseMetadata(
        value["base_token"],
        value["table_id"],
        value["url"],
        tuple((str(key), str(item)) for key, item in value.get("field_ids", [])),
        tuple((str(key), str(item)) for key, item in value.get("workflow_ids", [])),
    )


def save_base_metadata(self, metadata: BaseMetadata) -> None:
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
        """, ("feishu_inventory_base", value))
```

- [ ] **Step 4: Run state-store tests**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_state_store.py -v -p no:cacheprovider
```

Expected: all state-store tests pass.

- [ ] **Step 5: Commit metadata support**

```powershell
git add app/state_store.py tests/test_state_store.py
git commit -m "feat: persist inventory Base metadata"
```

---

### Task 4: Feishu Base Client and Workflow Lifecycle

**Files:**
- Create: `app/feishu_base.py`
- Create: `tests/test_feishu_base.py`

**Interfaces:**
- Consumes: `Settings`, optional `httpx.BaseTransport`, `BaseMetadata | None`.
- Produces: `ensure_inventory_base(metadata, current_month, next_month) -> BaseMetadata`.
- Produces: `list_inventory_records(metadata) -> list[RemoteAlertRecord]`.
- Produces: `apply_inventory_sync(metadata, plan) -> None`.

- [ ] **Step 1: Write failing HTTP contract tests**

Use this complete initial test module; later GREEN refactoring may extract repeated response helpers without changing assertions:

```python
import traceback

import httpx
import pytest

from app.config import Settings
from app.inventory_sync import InventorySyncPlan, RemoteAlertRecord
from app.state_store import BaseMetadata


def settings(tmp_path):
    return Settings(
        "https://example.test", 1536, "id", "secret",
        "https://example.test/hook", "cli_test", "app-secret", "folder-token",
        sales_plan_file_path=tmp_path / "plan.xlsx",
        state_db_path=tmp_path / "state.db",
    )


def metadata():
    return BaseMetadata("private-base-token", "tbl-one", "https://example.test/base")


def test_schema_uses_inventory_table_and_processing_field_types():
    from app.feishu_base import FIELD_SPECS, TABLE_NAME

    specs = dict(FIELD_SPECS)

    assert TABLE_NAME == "库存预警"
    assert FIELD_SPECS[0] == ("product", {"name": "商品", "type": "text"})
    assert specs["asin"] == {"name": "ASIN", "type": "text"}
    assert specs["operator"] == {
        "name": "运营", "type": "user", "multiple": False,
    }
    assert specs["status"] == {
        "name": "处理状态", "type": "select",
        "multiple": False,
        "options": [{"name": "待处理"}, {"name": "已完成"}],
    }
    assert specs["started_at"]["type"] == "datetime"
    assert specs["completed_at"]["type"] == "datetime"


def test_record_listing_reads_all_offset_pages_and_maps_record_ids(tmp_path):
    from app.feishu_base import FeishuBaseClient

    offsets = []

    def handler(request):
        if request.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={
                "code": 0, "tenant_access_token": "token", "expire": 7200,
            })
        offset = int(request.url.params["offset"])
        offsets.append(offset)
        return httpx.Response(200, json={"code": 0, "data": {
            "items": [{"record_id": f"rec-{offset}", "fields": {"ASIN": f"B{offset}"}}],
            "has_more": offset == 0,
        }})

    records = FeishuBaseClient(
        settings(tmp_path), httpx.MockTransport(handler)
    ).list_inventory_records(metadata())

    assert offsets == [0, 200]
    assert records == [
        RemoteAlertRecord("rec-0", {"ASIN": "B0"}),
        RemoteAlertRecord("rec-200", {"ASIN": "B200"}),
    ]


def test_workflow_bodies_record_completion_and_clear_on_reopen():
    from app.feishu_base import completion_workflow_body, reopen_workflow_body

    complete = completion_workflow_body("one")
    reopen = reopen_workflow_body("two")

    assert complete["steps"][0]["data"]["field_watch_info"][0]["value"] == [
        {"value_type": "option", "value": {"name": "已完成"}}
    ]
    assert complete["steps"][1]["data"]["field_values"][0]["value"] == [
        {"value_type": "ref", "value": "$.trigger_complete.startTime"}
    ]
    assert reopen["steps"][0]["data"]["field_watch_info"][0]["value"] == [
        {"value_type": "option", "value": {"name": "待处理"}}
    ]
    assert reopen["steps"][1]["data"]["field_values"][0]["value"] == []


def test_sync_batches_create_and_update_before_delete(tmp_path):
    from app.feishu_base import FeishuBaseClient

    paths = []

    def handler(request):
        paths.append(request.url.path)
        if request.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={
                "code": 0, "tenant_access_token": "token", "expire": 7200,
            })
        return httpx.Response(200, json={"code": 0, "data": {}})

    plan = InventorySyncPlan(
        tuple({"ASIN": f"C{i}"} for i in range(201)),
        tuple((f"rec-u-{i}", {"预计缺口": i}) for i in range(201)),
        tuple(f"rec-d-{i}" for i in range(201)),
    )
    FeishuBaseClient(
        settings(tmp_path), httpx.MockTransport(handler)
    ).apply_inventory_sync(metadata(), plan)

    business_paths = paths[1:]
    assert sum(path.endswith("/batch_create") for path in business_paths) == 2
    assert sum(path.endswith("/batch_update") for path in business_paths) == 2
    assert sum(path.endswith("/batch_delete") for path in business_paths) == 2
    first_delete = next(i for i, path in enumerate(business_paths)
                        if path.endswith("/batch_delete"))
    assert all(
        path.endswith(("/batch_create", "/batch_update"))
        for path in business_paths[:first_delete]
    )


def test_update_failure_prevents_delete(tmp_path):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    paths = []

    def handler(request):
        paths.append(request.url.path)
        if request.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={
                "code": 0, "tenant_access_token": "token", "expire": 7200,
            })
        code = 1254000 if request.url.path.endswith("/batch_update") else 0
        return httpx.Response(200, json={"code": code, "data": {}})

    plan = InventorySyncPlan(
        (), (("rec-u", {"预计缺口": 1}),), ("rec-d",),
    )
    with pytest.raises(FeishuBaseError):
        FeishuBaseClient(
            settings(tmp_path), httpx.MockTransport(handler)
        ).apply_inventory_sync(metadata(), plan)

    assert not any(path.endswith("/batch_delete") for path in paths)


def test_base_error_hides_credentials_tokens_and_response_body(tmp_path):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    def handler(request):
        if request.url.path.endswith("/tenant_access_token/internal"):
            return httpx.Response(200, json={
                "code": 0, "tenant_access_token": "token", "expire": 7200,
            })
        return httpx.Response(
            500, text="app-secret folder-token private-base-token private-data"
        )

    with pytest.raises(FeishuBaseError) as error:
        FeishuBaseClient(
            settings(tmp_path), httpx.MockTransport(handler)
        ).list_inventory_records(metadata())

    rendered = str(error.value) + "".join(traceback.format_exception(error.value))
    for secret in (
        "app-secret", "folder-token", "private-base-token", "private-data",
    ):
        assert secret not in rendered
```

- [ ] **Step 2: Run Base client tests and verify RED**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_feishu_base.py -v -p no:cacheprovider
```

Expected: collection fails with `ModuleNotFoundError: No module named 'app.feishu_base'`.

- [ ] **Step 3: Implement the Base v3 client**

Implement these constants and public methods in `app/feishu_base.py`:

```python
BASE_TITLE = "库存预警汇总（多维表格）"
TABLE_NAME = "库存预警"
COMPLETION_WORKFLOW = "库存预警完成时间记录"
REOPEN_WORKFLOW = "库存预警完成状态撤回"
MAX_BATCH = 200

FIELD_SPECS = (
    ("product", {"name": "商品", "type": "text"}),
    ("asin", {"name": "ASIN", "type": "text"}),
    ("sku", {"name": "自定义 SKU", "type": "text"}),
    ("operator", {"name": "运营", "type": "user", "multiple": False}),
    ("current_target", {"name": "当前月计划", "type": "number",
                        "style": {"type": "plain", "precision": 0}}),
    ("next_target", {"name": "下月计划", "type": "number",
                     "style": {"type": "plain", "precision": 0}}),
    ("required", {"name": "两月计划合计", "type": "number",
                  "style": {"type": "plain", "precision": 0}}),
    ("available", {"name": "可用库存", "type": "number",
                   "style": {"type": "plain", "precision": 0}}),
    ("delivering", {"name": "运输途中", "type": "number",
                    "style": {"type": "plain", "precision": 0}}),
    ("purchasing", {"name": "采购中", "type": "number",
                    "style": {"type": "plain", "precision": 0}}),
    ("support", {"name": "可支撑库存", "type": "number",
                 "style": {"type": "plain", "precision": 0}}),
    ("shortage", {"name": "预计缺口", "type": "number",
                  "style": {"type": "plain", "precision": 0}}),
    ("status", {
        "name": "处理状态",
        "type": "select",
        "multiple": False,
        "options": [{"name": "待处理"}, {"name": "已完成"}],
    }),
    ("started_at", {"name": "开始预警时间", "type": "datetime",
                    "style": {"format": "yyyy-MM-dd HH:mm"}}),
    ("completed_at", {"name": "处理完成时间", "type": "datetime",
                      "style": {"format": "yyyy-MM-dd HH:mm"}}),
)
```

Use the following Base v3 endpoints:

```text
POST /base/v3/bases
GET  /drive/v1/files?folder_token={configured_folder_token}&page_size=200
GET  /base/v3/bases/{base_token}/tables?limit=100&offset=0
POST /base/v3/bases/{base_token}/tables
GET  /base/v3/bases/{base_token}/tables/{table_id}/fields?limit=100&offset=0
PATCH /base/v3/bases/{base_token}/tables/{table_id}/fields/{field_id}
GET  /base/v3/bases/{base_token}/tables/{table_id}/records?limit=200&offset={offset}
POST /base/v3/bases/{base_token}/tables/{table_id}/records/batch_create
POST /base/v3/bases/{base_token}/tables/{table_id}/records/batch_update
POST /base/v3/bases/{base_token}/tables/{table_id}/records/batch_delete
POST /base/v3/bases/{base_token}/workflows/list
POST /base/v3/bases/{base_token}/workflows
PATCH /base/v3/bases/{base_token}/workflows/{workflow_id}/enable
```

The two workflow bodies are:

```python
def completion_workflow_body(client_token: str) -> dict:
    return {
        "client_token": client_token,
        "title": COMPLETION_WORKFLOW,
        "steps": [
            {
                "id": "trigger_complete",
                "type": "SetRecordTrigger",
                "title": "处理状态变为已完成",
                "next": "set_completed_at",
                "data": {
                    "table_name": TABLE_NAME,
                    "field_watch_info": [{
                        "field_name": "处理状态",
                        "operator": "is",
                        "value": [{"value_type": "option", "value": {"name": "已完成"}}],
                    }],
                    "trigger_control_list": [],
                    "condition_list": None,
                },
            },
            {
                "id": "set_completed_at",
                "type": "SetRecordAction",
                "title": "记录处理完成时间",
                "next": None,
                "data": {
                    "table_name": TABLE_NAME,
                    "ref_info": {"step_id": "trigger_complete"},
                    "field_values": [{
                        "field_name": "处理完成时间",
                        "value": [{"value_type": "ref", "value": "$.trigger_complete.startTime"}],
                    }],
                },
            },
        ],
    }


def reopen_workflow_body(client_token: str) -> dict:
    body = completion_workflow_body(client_token)
    body["title"] = REOPEN_WORKFLOW
    body["steps"][0]["id"] = "trigger_reopen"
    body["steps"][0]["title"] = "处理状态变为待处理"
    body["steps"][0]["next"] = "clear_completed_at"
    body["steps"][0]["data"]["field_watch_info"][0]["value"][0]["value"]["name"] = "待处理"
    body["steps"][1]["id"] = "clear_completed_at"
    body["steps"][1]["title"] = "清空处理完成时间"
    body["steps"][1]["data"]["ref_info"] = {"step_id": "trigger_reopen"}
    body["steps"][1]["data"]["field_values"][0]["value"] = []
    return body
```

`ensure_inventory_base` must discover one `bitable` Drive item by exact title when metadata is absent, reject multiple matches, create when absent, validate one exact `库存预警` table, validate all field types/options, rename the two month field names through their stable IDs, discover workflows by exact title, create missing workflows, enable disabled workflows, and return refreshed metadata.

`apply_inventory_sync` must chunk creates, updates, and deletes with `range(0, len(items), 200)`, use submitted field names in record bodies, and execute every delete batch only after all create and update batches return success.

- [ ] **Step 4: Run Base client tests and refactor only after GREEN**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_feishu_base.py -v -p no:cacheprovider
```

Expected: all Base client tests pass with no warnings.

- [ ] **Step 5: Commit the Base client**

```powershell
git add app/feishu_base.py tests/test_feishu_base.py
git commit -m "feat: synchronize alerts with Feishu Base"
```

---

### Task 5: Replace Snapshot Publishing in the Job

**Files:**
- Modify: `app/main.py`
- Modify: `tests/test_main.py`

**Interfaces:**
- `run(settings, now, reader=None, saihe=None, notifier=None, store=None, base_client=None, directory_client=None)` replaces the `sheet_client` dependency.
- Existing inventory state, issue notifications, audit completion, and exit semantics remain unchanged.

- [ ] **Step 1: Replace test doubles and write failing job-level tests**

Add a `BaseClient` fake that records this order:

```python
class BaseClient:
    def __init__(self, remote=(), fail_apply=False):
        self.remote = list(remote)
        self.fail_apply = fail_apply
        self.calls = []
        self.plans = []

    def ensure_inventory_base(self, metadata, current_month, next_month):
        from app.state_store import BaseMetadata
        self.calls.append("ensure")
        return BaseMetadata(
            "base", "table", "https://example.test/base", (), (
                ("complete", "wkf1"), ("reopen", "wkf2"),
            ),
        )

    def list_inventory_records(self, metadata):
        self.calls.append("list")
        return self.remote

    def apply_inventory_sync(self, metadata, plan):
        self.calls.append("apply")
        self.plans.append(plan)
        if self.fail_apply:
            raise RuntimeError("base unavailable")


class DirectoryClient:
    def __init__(self, result=None, error=None):
        self.result = result or {"沈涛": "ou-shentao"}
        self.error = error
        self.calls = []

    def resolve_operator_ids(self, names):
        self.calls.append(set(names))
        if self.error:
            raise self.error
        return self.result


def run_job(config, now, reader, saihe, notifier, store, base=None, directory=None):
    from app.main import run
    return run(
        config, now, reader, saihe, notifier, store,
        base_client=base or BaseClient(),
        directory_client=directory or DirectoryClient(),
    )
```

Add these tests after updating the local `run_job` helper to pass `base_client=base`:

```python
def test_run_preserves_process_fields_across_daily_updates(tmp_path):
    from app.inventory_sync import RemoteAlertRecord

    config = settings(tmp_path)
    notifier = Notifier()
    store = StateStore(config.state_db_path)
    base = BaseClient([RemoteAlertRecord("rec1", {
        "ASIN": KEY.asin,
        "预计缺口": 10,
        "处理状态": "已完成",
        "开始预警时间": "2026-07-20 08:00:00",
        "处理完成时间": "2026-07-21 12:00:00",
    })])

    summary = run_job(config, NOW, Reader(), Saihe(), notifier, store, base)

    assert summary.succeeded is True
    fields = base.plans[0].updates[0][1]
    assert fields["预计缺口"] == 120
    assert fields["运营"] == [{"id": "ou-shentao"}]
    assert "处理状态" not in fields
    assert "开始预警时间" not in fields
    assert "处理完成时间" not in fields
    assert notifier.summaries == [(1, "https://example.test/base")]


def test_run_deletes_resolved_asin_and_notifies_with_base_url(tmp_path):
    from app.inventory_sync import RemoteAlertRecord

    class RecoveredSaihe:
        def get_listing_stock(self, asins):
            return [ListingStock(
                KEY, 1, 9, "Amazon-US",
                Decimal("250"), Decimal("20"), Decimal("10"),
            )]

    config = settings(tmp_path)
    notifier = Notifier()
    base = BaseClient([RemoteAlertRecord("rec1", {"ASIN": KEY.asin})])

    summary = run_job(
        config, NOW, Reader(), RecoveredSaihe(), notifier,
        StateStore(config.state_db_path), base,
    )

    assert summary.succeeded is True
    assert base.plans[0].delete_record_ids == ("rec1",)
    assert notifier.summaries == [(0, "https://example.test/base")]


def test_duplicate_remote_asin_fails_without_applying_or_success_summary(tmp_path):
    from app.inventory_sync import RemoteAlertRecord

    config = settings(tmp_path)
    notifier = Notifier()
    base = BaseClient([
        RemoteAlertRecord("one", {"ASIN": KEY.asin}),
        RemoteAlertRecord("two", {"ASIN": KEY.asin.lower()}),
    ])

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        StateStore(config.state_db_path), base,
    )

    assert summary.succeeded is False
    assert "apply" not in base.calls
    assert notifier.summaries == []
    assert len(notifier.task_failures) == 1


def test_base_failure_does_not_commit_shortage_state_or_send_success_summary(tmp_path):
    config = settings(tmp_path)
    notifier = Notifier()
    store = StateStore(config.state_db_path)
    base = BaseClient(fail_apply=True)

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier, store, base,
    )

    assert summary.succeeded is False
    assert store.active_keys("SHORTAGE") == set()
    assert notifier.summaries == []
    assert len(notifier.task_failures) == 1


def test_unresolved_operator_fails_before_any_base_call(tmp_path):
    from app.feishu_directory import OperatorResolutionError

    config = settings(tmp_path)
    notifier = Notifier()
    base = BaseClient()
    directory = DirectoryClient(
        error=OperatorResolutionError("operator not found: 沈涛")
    )

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        StateStore(config.state_db_path), base, directory,
    )

    assert summary.succeeded is False
    assert directory.calls == [{"沈涛"}]
    assert base.calls == []
    assert notifier.summaries == []
    assert len(notifier.task_failures) == 1
```

- [ ] **Step 2: Run main tests and verify RED**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_main.py -v -p no:cacheprovider
```

Expected: failures show `run()` still calls `replace_inventory_rows`.

- [ ] **Step 3: Integrate Base synchronization**

Replace the Sheet imports with:

```python
from app.feishu_base import FeishuBaseClient
from app.feishu_directory import FeishuDirectoryClient
from app.inventory_sync import plan_inventory_sync
```

Change the function signature and dependency initialization to:

```python
def run(
    settings: Settings, now: datetime, reader=None, saihe=None, notifier=None,
    store=None, base_client=None, directory_client=None,
) -> RunSummary:
    reader = reader or KingsoftWorkbookReader()
    saihe = saihe or SaiheClient(settings)
    notifier = notifier or FeishuNotifier(settings)
    store = store or StateStore(settings.state_db_path)
    base_client = base_client or FeishuBaseClient(settings)
    directory_client = directory_client or FeishuDirectoryClient(settings)
```

Replace the complete old metadata/build-values/cleanup/replace block with:

```python
    operator_ids = directory_client.resolve_operator_ids({
        value.plan.operator for value in shortages
    })
    metadata = base_client.ensure_inventory_base(
        store.get_base_metadata(),
        current_month,
        next_month(current_month),
    )
    remote_records = base_client.list_inventory_records(metadata)
    sync_plan = plan_inventory_sync(
        shortages, remote_records, now, operator_ids,
    )
    base_client.apply_inventory_sync(metadata, sync_plan)
    store.save_base_metadata(metadata)
```

Keep shortage state updates after `apply_inventory_sync` succeeds. Send:

```python
notifier.send_inventory_summary(len(shortages), metadata.url)
```

Delete the `replace`, `build_inventory_sheet_values`, `FeishuSheetClient`, and cleanup-high-water logic imports/usages from `app/main.py`. Do not delete `app/feishu_sheet.py`, `SheetMetadata`, or legacy Sheet tests.

- [ ] **Step 4: Run main and focused integration tests**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_main.py tests/test_inventory_sync.py tests/test_feishu_directory.py tests/test_feishu_base.py tests/test_state_store.py -v -p no:cacheprovider
```

Expected: all focused tests pass.

- [ ] **Step 5: Commit job integration**

```powershell
git add app/main.py tests/test_main.py
git commit -m "feat: publish inventory alerts through Base sync"
```

---

### Task 6: Operational Documentation and Full Verification

**Files:**
- Modify: `README.md`

**Interfaces:**
- Documents Base v3 permissions, migration behavior, workflow recovery, and pilot checks.

- [ ] **Step 1: Update README behavior and setup**

Document these exact operational facts:

```markdown
- 任务使用飞书多维表格“库存预警汇总（多维表格）”中的“库存预警”数据表。
- 原普通电子表格保留但不再更新。
- 应用需要 Base 的查看、创建、编辑、删除记录、字段和工作流权限，以及目标共享文件夹权限。
- 应用需要通讯录基本信息、部门组织架构、用户基本信息和用户 open_id 读取权限；通讯录可见范围需覆盖所有运营人员。
- “运营”是单值人员字段；计划表姓名必须唯一解析为一个飞书用户，无法解析或同名多人时任务在 Base 记录变更前失败。
- 首次运行会创建/发现唯一同名 Base，校验 15 个字段，并启用“完成时间记录”和“完成状态撤回”工作流。
- ASIN 相同只更新库存字段；三个处理字段保留；开始时间为空时补写。
- 预警解除删除记录；再次预警创建新记录并重新进入待处理。
- 重复 ASIN 或工作流/字段异常会使任务失败，且不会发送成功汇总。
```

Replace the old pilot instruction that expects a 12-column ordinary Sheet with a check for the `库存预警` Base table, 15 fields, two enabled workflows, immediate completion timestamping, and notification URL access.

- [ ] **Step 2: Run the complete test suite**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest -v `
  --basetemp "$env:TEMP\inventory-alert-pytest-$PID" `
  -p no:cacheprovider
```

Expected: zero failed tests and no warnings from project code.

- [ ] **Step 3: Run bytecode compilation**

Run:

```powershell
.\.venv\Scripts\python.exe -m compileall -q app tests
```

Expected: exit code 0 with no output.

- [ ] **Step 4: Review requirement coverage and repository diff**

Run:

```powershell
git diff --check
git status --short
git diff --stat
```

Verify explicitly:

- ASIN-keyed create/update/delete exists.
- All three process-field preservation rules are tested.
- Both immediate workflows are created and enabled.
- The operator field is a single-value user field populated with resolved `open_id` values.
- Missing or ambiguous operator names prevent every Base record mutation.
- Duplicate ASIN fails before mutation.
- Ordinary Sheet code is no longer called by `main.py`.
- README names the data table `库存预警`.

- [ ] **Step 5: Commit documentation**

```powershell
git add README.md
git commit -m "docs: describe inventory Base operations"
```
