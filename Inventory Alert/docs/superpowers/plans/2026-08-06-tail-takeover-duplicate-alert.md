# Tail Takeover Duplicate Alert Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Duplicate every shortage record whose ASIN is listed in `data/尾部接管产品.csv`, assigning the duplicate to 张京涛 across all three Base tables while deleting all records for an ASIN when its alert ends.

**Architecture:** Add a focused takeover-ASIN loader that reads the file by content as an Excel workbook. Expand desired sync records from one ASIN to one or two `(ASIN, operator open_id)` targets, use that composite key for updates, and retain ASIN-level stale deletion. The multi-department orchestration loads the set once, resolves 张京涛 only when needed, and passes the set into every table's sync planner.

**Tech Stack:** Python 3.12, openpyxl, pytest, existing Feishu Base synchronization layer.

## Global Constraints

- Apply the rule to `department2_us`, `department1_de`, and `department1_uk`.
- Normalize ASINs by trimming whitespace and converting to uppercase.
- `data/尾部接管产品.csv` has an Excel workbook payload despite its `.csv` suffix.
- Missing, malformed, or header-incompatible takeover files fail the run before Base mutations.
- Preserve process fields independently for the original and takeover records.
- Match updates by normalized ASIN plus operator `open_id`.
- Delete all remote records for an ASIN when that ASIN is absent from the current shortage set.
- Do not duplicate when the original operator is 张京涛.

---

### Task 1: Takeover ASIN File Reader

**Files:**
- Create: `app/tail_takeover.py`
- Create: `tests/test_tail_takeover.py`

**Interfaces:**
- Produces: `load_tail_takeover_asins(path: Path) -> frozenset[str]`
- Produces: `TailTakeoverFileError(ValueError)` for missing, unreadable, or invalid input.

- [ ] **Step 1: Write failing reader tests**

Create real in-memory workbooks saved under a `.csv` filename. Assert that `load_tail_takeover_asins()` returns `frozenset({"B001", "B002"})` for cells `" b001 "`, `"B002"`, and a repeated `"b001"`. Add separate tests asserting `TailTakeoverFileError` for a missing path, non-workbook bytes, and a workbook whose first sheet lacks an `ASIN` header.

- [ ] **Step 2: Verify the tests fail for the missing module**

Run: `.venv\Scripts\python.exe -m pytest tests/test_tail_takeover.py -v`

Expected: collection fails because `app.tail_takeover` does not exist.

- [ ] **Step 3: Implement the minimal content-based loader**

In `app/tail_takeover.py`, define `TailTakeoverFileError` and `load_tail_takeover_asins(path)`. Read bytes, wrap them in `io.BytesIO`, call `openpyxl.load_workbook(..., read_only=True, data_only=True)`, locate the trimmed `ASIN` header in the first row of the first sheet, normalize subsequent nonblank cells, and close the workbook in `finally`. Wrap filesystem and workbook parsing errors in a sanitized `TailTakeoverFileError` that includes the path but not workbook contents.

- [ ] **Step 4: Verify reader tests pass**

Run: `.venv\Scripts\python.exe -m pytest tests/test_tail_takeover.py -v`

Expected: all reader tests pass.

- [ ] **Step 5: Commit the reader**

```powershell
git add app/tail_takeover.py tests/test_tail_takeover.py
git commit -m "feat: load tail takeover ASINs"
```

### Task 2: Composite-Key Inventory Synchronization

**Files:**
- Modify: `app/inventory_sync.py`
- Modify: `tests/test_inventory_sync.py`

**Interfaces:**
- Modifies: `plan_inventory_sync(evaluations, remote_records, now, operator_ids, takeover_asins=frozenset(), takeover_operator_name="张京涛") -> InventorySyncPlan`
- Internal desired/remote identity: `(normalized_asin: str, operator_open_id: str)`.

- [ ] **Step 1: Write failing duplication and matching tests**

Add tests with literal assertions proving: a matching ASIN creates two records with operator IDs `ou-original` and `ou-zhangj`; a nonmatching ASIN creates one; an original already owned by 张京涛 creates one; and two existing records for one ASIN but different operator IDs are matched independently and preserve their own process fields.

- [ ] **Step 2: Run focused tests and observe the missing-argument failure**

Run: `.venv\Scripts\python.exe -m pytest tests/test_inventory_sync.py -k "takeover or duplicate" -v`

Expected: FAIL because `plan_inventory_sync` does not accept or apply `takeover_asins`.

- [ ] **Step 3: Implement desired record expansion**

Keep rejecting duplicate source evaluations by ASIN. After building the original fields, add a second desired entry only when the normalized ASIN is in `takeover_asins` and its original operator ID differs from `operator_ids[takeover_operator_name]`. Copy the business fields and replace only `运营` with `[{'id': takeover_id}]`.

- [ ] **Step 4: Implement composite remote indexing**

Parse each remote record's `运营` cell with the existing person-ID normalizer and require exactly one usable ID for composite matching. Reject duplicates only when both normalized ASIN and operator ID repeat. Preserve blank-ASIN deletion behavior and report malformed operator data as a deterministic sync error rather than selecting an arbitrary record.

- [ ] **Step 5: Verify composite update tests pass**

Run: `.venv\Scripts\python.exe -m pytest tests/test_inventory_sync.py -k "takeover or duplicate or matching_asin" -v`

Expected: all selected tests pass.

- [ ] **Step 6: Write failing deletion tests**

Add one test where an absent desired ASIN has original and 张京涛 records and assert both record IDs are deleted. Add another where the ASIN remains desired but is removed from `takeover_asins`; assert only the 张京涛 record is deleted.

- [ ] **Step 7: Run deletion tests and observe the stale-key failure**

Run: `.venv\Scripts\python.exe -m pytest tests/test_inventory_sync.py -k "deletes_all_records_for_stale_asin or removes_takeover_copy" -v`

Expected: at least one test fails because stale handling does not yet distinguish ASIN-level expiry from composite desired records.

- [ ] **Step 8: Implement ASIN-level expiry plus composite cleanup**

For every remote composite key not present in desired composites, delete it. This deletes both records when the ASIN is absent from desired evaluations and deletes only the takeover copy when the ASIN remains but no longer expands to 张京涛. Keep deterministic ordering by normalized ASIN and operator ID.

- [ ] **Step 9: Run the full inventory sync tests**

Run: `.venv\Scripts\python.exe -m pytest tests/test_inventory_sync.py -v`

Expected: all tests pass, including updated legacy duplicate-ASIN expectations.

- [ ] **Step 10: Commit composite synchronization**

```powershell
git add app/inventory_sync.py tests/test_inventory_sync.py
git commit -m "feat: sync takeover alert copies"
```

### Task 3: Three-Table Orchestration and Operator Resolution

**Files:**
- Modify: `app/config.py`
- Modify: `.env.example`
- Modify: `app/multi_department.py`
- Modify: `tests/test_config.py`
- Modify: `tests/test_multi_department.py`

**Interfaces:**
- Adds: `Settings.tail_takeover_file_path: Path = Path("data/尾部接管产品.csv")`
- Environment override: `TAIL_TAKEOVER_FILE_PATH`
- Consumes: `load_tail_takeover_asins(settings.tail_takeover_file_path)`
- Consumes: the Task 2 `plan_inventory_sync(..., takeover_asins=...)` parameter.

- [ ] **Step 1: Write failing configuration tests**

Assert the Settings default path equals `data/尾部接管产品.csv` and `Settings.from_env()` respects `TAIL_TAKEOVER_FILE_PATH` without making it a required variable.

- [ ] **Step 2: Verify configuration tests fail**

Run: `.venv\Scripts\python.exe -m pytest tests/test_config.py -k "tail_takeover" -v`

Expected: FAIL because the setting does not exist.

- [ ] **Step 3: Add the setting and documented environment override**

Add the dataclass field, populate it with `Path(os.getenv("TAIL_TAKEOVER_FILE_PATH", "data/尾部接管产品.csv").strip())`, and document the variable in `.env.example`.

- [ ] **Step 4: Verify configuration tests pass**

Run: `.venv\Scripts\python.exe -m pytest tests/test_config.py -k "tail_takeover" -v`

Expected: all selected tests pass.

- [ ] **Step 5: Write failing orchestration test**

In `tests/test_multi_department.py`, provide a temporary takeover workbook containing `US-ASIN`, `DE-ASIN`, and `UK-ASIN`; adjust fixtures so all three become shortages. Assert the directory resolver receives original operator names plus `张京涛`, and assert each captured `InventorySyncPlan` contains an original record and a takeover record for its dataset ASIN. Also assert the file is loaded before the first `ensure_inventory_base` call by using an invalid file and verifying zero Base calls.

- [ ] **Step 6: Run orchestration test and observe missing takeover behavior**

Run: `.venv\Scripts\python.exe -m pytest tests/test_multi_department.py -k "tail_takeover" -v`

Expected: FAIL because the orchestration neither reads the file nor resolves/passes 张京涛.

- [ ] **Step 7: Wire the loader into the multi-department run**

Load takeover ASINs once before operator resolution and before the Base ensure loop. Determine separately whether department 2 and department 1 shortages intersect the set; when either does, add `张京涛` to names passed to `resolve_operator_ids`, and include the resolved ID in the corresponding department notification map. Pass the same normalized set to all three `plan_inventory_sync` calls. Pending-record counting then produces 张京涛's actual per-table counts and the existing notification planner can deliver the matching personal reminder.

- [ ] **Step 8: Verify orchestration tests pass**

Run: `.venv\Scripts\python.exe -m pytest tests/test_multi_department.py -v`

Expected: all multi-department tests pass.

- [ ] **Step 9: Commit orchestration**

```powershell
git add app/config.py .env.example app/multi_department.py tests/test_config.py tests/test_multi_department.py
git commit -m "feat: apply takeover rules to all alert tables"
```

### Task 4: Documentation and Full Verification

**Files:**
- Modify: `README.md`

**Interfaces:**
- Documents the new input file, duplicate-record semantics, notification behavior, and ASIN-level deletion.

- [ ] **Step 1: Update operational documentation**

Document that all three tables create a 张京涛 copy for listed ASINs, that the supplied `.csv` is parsed as an Excel workbook, that failures stop before Base changes, and that alert resolution removes every record sharing the ASIN.

- [ ] **Step 2: Run formatting and focused verification**

Run: `git diff --check`

Run: `.venv\Scripts\python.exe -m pytest tests/test_tail_takeover.py tests/test_inventory_sync.py tests/test_config.py tests/test_multi_department.py -v`

Expected: no diff errors and all focused tests pass.

- [ ] **Step 3: Run the complete test suite**

Run: `.venv\Scripts\python.exe -m pytest -q`

Expected: zero failures.

- [ ] **Step 4: Inspect the final diff and requirements**

Confirm no unrelated user-owned files are staged or changed; map every design requirement to a passing test; verify the real `data/尾部接管产品.csv` loads and produces a nonempty normalized ASIN set without printing its full contents.

- [ ] **Step 5: Commit documentation**

```powershell
git add README.md docs/superpowers/plans/2026-08-06-tail-takeover-duplicate-alert.md
git commit -m "docs: explain tail takeover alerts"
```
