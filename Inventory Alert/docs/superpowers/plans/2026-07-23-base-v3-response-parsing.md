# Base v3 Response Parsing Compatibility Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the inventory alert client parse the live Feishu Base v3 table, field, and record response formats so the existing `库存预警` table can be reused and synchronized.

**Architecture:** Keep endpoint contracts explicit. The existing offset paginator accepts the expected collection key for table and field endpoints, while a dedicated record decoder validates and converts the v3 columnar response into `RemoteAlertRecord` objects.

**Tech Stack:** Python 3.12, httpx, pytest, Feishu Base v3 API

## Global Constraints

- Do not delete or rename the platform-created default table.
- Do not create another managed Base or another `库存预警` table.
- Reject malformed API responses instead of treating them as empty collections.
- Preserve credential and response-body redaction in raised errors.
- Implement each behavior with a failing test before production code.
- Execute inline in the current session; do not use subagents.

---

### Task 1: Parse Endpoint-Specific Table and Field Collections

**Files:**
- Modify: `tests/test_feishu_base.py`
- Modify: `app/feishu_base.py`

**Interfaces:**
- Consumes: `FeishuBaseClient._offset_items(path, limit, invalid_message, collection_key)`
- Produces: table discovery from `data.tables` and field validation from `data.fields`

- [ ] **Step 1: Change the existing schema test fixture to the live keys**

Update `test_ensure_validates_schema_renames_month_fields_and_enables_workflows` so its handlers return:

```python
if request.url.path.endswith("/tables"):
    return httpx.Response(200, json={"code": 0, "data": {
        "tables": [{"table_id": "tbl-one", "name": TABLE_NAME}],
        "total": 1,
    }})
if request.url.path.endswith("/fields"):
    return httpx.Response(200, json={"code": 0, "data": {
        "fields": field_items(),
        "total": len(field_items()),
    }})
```

Also assert that no `POST` request was made to a path ending in `/tables`.

- [ ] **Step 2: Run the focused test and verify the live shape fails**

Run:

```powershell
& .\.venv\Scripts\python.exe -m pytest tests/test_feishu_base.py::test_ensure_validates_schema_renames_month_fields_and_enables_workflows -q
```

Expected: FAIL because `_offset_items` reads `data.items`, sees no inventory table, and attempts to create a table.

- [ ] **Step 3: Make the paginator require an endpoint-specific key**

Change the call sites:

```python
tables = self._offset_items(
    path,
    limit=100,
    invalid_message="Feishu table listing response was invalid",
    collection_key="tables",
)

fields = self._offset_items(
    path,
    limit=100,
    invalid_message="Feishu field listing response was invalid",
    collection_key="fields",
)
```

Change the helper:

```python
def _offset_items(
    self,
    path: str,
    limit: int,
    invalid_message: str,
    collection_key: str,
) -> list[dict]:
    items: list[dict] = []
    offset = 0
    while True:
        payload = self._request(
            "GET", path, params={"limit": limit, "offset": offset}
        )
        data = self._data(payload, invalid_message)
        page = data.get(collection_key)
        if not isinstance(page, list) or not all(
            isinstance(item, dict) for item in page
        ):
            raise FeishuBaseError(invalid_message)
        items.extend(page)
        if not data.get("has_more"):
            return items
        offset += limit
```

- [ ] **Step 4: Run the focused Base schema tests**

Run:

```powershell
& .\.venv\Scripts\python.exe -m pytest tests/test_feishu_base.py -q
```

Expected: PASS after updating every table/field mock response in this test module to use `tables` and `fields`.

- [ ] **Step 5: Commit the endpoint collection parser**

```powershell
git add app/feishu_base.py tests/test_feishu_base.py
git commit -m "fix: parse Base v3 table and field collections"
```

### Task 2: Decode Base v3 Columnar Record Responses

**Files:**
- Modify: `tests/test_feishu_base.py`
- Modify: `app/feishu_base.py`

**Interfaces:**
- Consumes: Base v3 `data`, `fields`, `field_id_list`, `record_id_list`, and `has_more`
- Produces: `FeishuBaseClient._decode_record_page(data: Mapping) -> list[RemoteAlertRecord]`

- [ ] **Step 1: Replace the record pagination test with a v3 columnar response**

Use this handler body in `test_record_listing_reads_all_offset_pages_and_maps_record_ids`:

```python
return httpx.Response(200, json={"code": 0, "data": {
    "data": [[f"B{offset}", offset]],
    "fields": ["ASIN", "预计缺口"],
    "field_id_list": ["fld-asin", "fld-shortage"],
    "record_id_list": [f"rec-{offset}"],
    "has_more": offset == 0,
}})
```

Keep the existing assertions for offsets and change the expected field mappings to:

```python
[
    RemoteAlertRecord("rec-0", {"ASIN": "B0", "预计缺口": 0}),
    RemoteAlertRecord("rec-200", {"ASIN": "B200", "预计缺口": 200}),
]
```

- [ ] **Step 2: Add a malformed-array regression test**

```python
def test_record_listing_rejects_misaligned_columnar_arrays(tmp_path):
    from app.feishu_base import FeishuBaseClient, FeishuBaseError

    def handler(request):
        if request.url.path.endswith("/tenant_access_token/internal"):
            return token_response()
        return httpx.Response(200, json={"code": 0, "data": {
            "data": [["B1"]],
            "fields": ["ASIN"],
            "field_id_list": ["fld-asin"],
            "record_id_list": [],
            "has_more": False,
        }})

    with pytest.raises(
        FeishuBaseError, match="record listing response was invalid"
    ):
        FeishuBaseClient(
            settings(tmp_path), httpx.MockTransport(handler)
        ).list_inventory_records(metadata())
```

- [ ] **Step 3: Run both record tests and verify they fail**

Run:

```powershell
& .\.venv\Scripts\python.exe -m pytest tests/test_feishu_base.py -k "record_listing_reads or misaligned_columnar" -q
```

Expected: the valid columnar test returns no records, and the malformed-array test does not raise.

- [ ] **Step 4: Implement the dedicated columnar decoder**

Replace the `items` loop in `list_inventory_records` with:

```python
records.extend(self._decode_record_page(data))
```

Add:

```python
@staticmethod
def _decode_record_page(data: Mapping) -> list[RemoteAlertRecord]:
    invalid = "Feishu record listing response was invalid"
    rows = data.get("data")
    fields = data.get("fields")
    field_ids = data.get("field_id_list")
    record_ids = data.get("record_id_list")
    if not all(isinstance(value, list) for value in (
        rows, fields, field_ids, record_ids
    )):
        raise FeishuBaseError(invalid)
    if len(fields) != len(field_ids) or len(rows) != len(record_ids):
        raise FeishuBaseError(invalid)
    if not all(isinstance(name, str) for name in fields):
        raise FeishuBaseError(invalid)

    records: list[RemoteAlertRecord] = []
    for record_id, row in zip(record_ids, rows, strict=True):
        if not record_id or not isinstance(row, list):
            raise FeishuBaseError(invalid)
        if len(row) != len(fields):
            raise FeishuBaseError(invalid)
        records.append(RemoteAlertRecord(
            str(record_id), dict(zip(fields, row, strict=True))
        ))
    return records
```

- [ ] **Step 5: Run focused and full automated tests**

Run:

```powershell
& .\.venv\Scripts\python.exe -m pytest tests/test_feishu_base.py -q
& .\.venv\Scripts\python.exe -m pytest -q
```

Expected: all tests pass with no errors or warnings.

- [ ] **Step 6: Commit the v3 record decoder**

```powershell
git add app/feishu_base.py tests/test_feishu_base.py
git commit -m "fix: decode Base v3 columnar records"
```

### Task 3: Run and Verify the Live Inventory Alert Synchronization

**Files:**
- Inspect: `data/inventory_alert.db`
- Inspect: live Feishu Base `VRSvboaLnaIWS2sCkTdcyDhmn7a`

**Interfaces:**
- Consumes: `scripts/run_inventory_alert.ps1`
- Produces: synchronized records in the existing `库存预警` table and saved Base metadata

#### Live-Test Amendment: Encode Base v3 Write Requests

The first live run reached `records/batch_create` and returned Feishu error
`800010701`, stating that `records` is not a recognized request key. Before
continuing the remaining live steps:

- add a failing payload test for all three operations;
- encode batch create as `{"fields": [...], "rows": [[...]]}`;
- encode batch update as
  `{"update_records": {"<record_id>": {"<field>": "<value>"}}}`;
- encode batch delete as `{"record_id_list": ["<record_id>"]}`;
- run the focused Base tests and the complete suite;
- commit the write-request compatibility fix.

- [ ] **Step 1: Record the pre-run table IDs**

Use a read-only Base API call and verify the inventory table list contains exactly one table named `库存预警`, with ID `tbl6I27dFnFyrvtS`.

- [ ] **Step 2: Run the real task**

Run:

```powershell
& .\scripts\run_inventory_alert.ps1
```

Expected: the task completes without a permission, field-validation, workflow, or record-sync error.

- [ ] **Step 3: Verify the live Base state**

Use read-only Base API calls to confirm:

- the existing inventory table ID is unchanged;
- all fifteen required fields remain present;
- no second `库存预警` table was created;
- records can be decoded and each non-empty ASIN is unique;
- both completion-time workflows exist and are enabled.

- [ ] **Step 4: Verify synchronization invariants**

Compare the decoded live records with the expected alert evaluations:

- new ASINs have `处理状态=待处理` and a non-empty `开始预警时间`;
- business fields match the current source data;
- `处理状态`, `开始预警时间`, and `处理完成时间` are not overwritten for matching ASINs;
- ASINs no longer in the expected alert set are absent.

- [ ] **Step 5: Re-run the task to prove idempotency**

Run:

```powershell
& .\scripts\run_inventory_alert.ps1
```

Expected: no duplicate table or duplicate ASIN is created and preserved process fields remain unchanged.

- [ ] **Step 6: Run the final verification suite**

Run:

```powershell
& .\.venv\Scripts\python.exe -m pytest -q
git status --short
```

Expected: all tests pass and the worktree contains no unexpected changes.
