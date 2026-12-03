# Skip Blank Current Targets Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Silently skip inventory evaluation when the current or following month's target is blank while retaining alerts for nonblank invalid targets.

**Architecture:** The workbook reader will omit blank month cells from `SalesPlan.monthly_targets` but continue rejecting nonblank invalid values. The alert engine will treat a missing current-period target as an intentional skip instead of a data issue, keeping date awareness out of the reader.

**Tech Stack:** Python 3.11+, openpyxl, pytest

## Global Constraints

- A blank current-month or next-month target silently skips the product.
- Zero is a valid non-negative target and must not be treated as blank.
- Nonblank text and negative targets remain `INVALID_TARGET` issues.
- Existing missing-key, duplicate-conflict, Listing-match, and inventory-alert behavior remains unchanged.

---

### Task 1: Preserve plans with blank month cells

**Files:**
- Modify: `tests/test_kingsoft_reader.py`
- Modify: `app/kingsoft_reader.py`

**Interfaces:**
- Consumes: `KingsoftWorkbookReader.load_sales_plan(path: Path) -> tuple[list[SalesPlan], list[DataIssue]]`
- Produces: `SalesPlan.monthly_targets` containing every valid nonblank month and omitting blank months.

- [ ] **Step 1: Add failing reader tests**

Add tests that create one row with a blank August target and assert the plan remains with August absent and no issues, plus a row with `"invalid"` in August and assert `INVALID_TARGET` remains:

```python
def test_blank_month_is_omitted_without_issue(tmp_path):
    from app.kingsoft_reader import KingsoftWorkbookReader

    path = make_workbook(tmp_path, [
        target_row("WD0000008", "B0192VWSSY", "沈涛", "48片叠叠高", [None, 90, 100, 110, 120]),
    ])
    plans, issues = KingsoftWorkbookReader().load_sales_plan(path)

    assert len(plans) == 1
    assert "2026-08" not in plans[0].monthly_targets
    assert plans[0].monthly_targets["2026-09"] == Decimal("90")
    assert issues == []


def test_nonblank_invalid_month_remains_issue(tmp_path):
    from app.kingsoft_reader import KingsoftWorkbookReader

    path = make_workbook(tmp_path, [
        target_row("WD0000008", "B0192VWSSY", "沈涛", "48片叠叠高", ["invalid", 90, 100, 110, 120]),
    ])
    plans, issues = KingsoftWorkbookReader().load_sales_plan(path)

    assert plans == []
    assert issues[0].code == "INVALID_TARGET"
```

- [ ] **Step 2: Verify the blank-month test fails**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_kingsoft_reader.py::test_blank_month_is_omitted_without_issue -v`

Expected: FAIL because the reader returns no plan and one `INVALID_TARGET`.

- [ ] **Step 3: Parse only nonblank month cells**

Replace the target dictionary comprehension with explicit blank filtering while keeping normalization for nonblank cells:

```python
targets = {
    month: normalize_decimal(row[index])
    for month, index in months.items()
    if row[index] is not None and str(row[index]).strip()
}
```

- [ ] **Step 4: Verify both reader behaviors**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_kingsoft_reader.py -v`

Expected: all reader tests PASS, including the retained `INVALID_TARGET` case.

### Task 2: Silently skip missing current-period targets

**Files:**
- Modify: `tests/test_alert_engine.py`
- Modify: `app/alert_engine.py`

**Interfaces:**
- Consumes: `evaluate_inventory(plans, listings, current_month) -> tuple[list[InventoryEvaluation], list[DataIssue]]`
- Produces: empty evaluations and empty issues for a plan missing the current or following month's target.

- [ ] **Step 1: Change and extend failing engine tests**

Replace `test_missing_next_month_is_issue` and add a current-month case:

```python
def test_missing_next_month_is_silently_skipped():
    from app.alert_engine import evaluate_inventory

    result, issues = evaluate_inventory([plan({"2026-12": 100})], [stock(10)], "2026-12")

    assert result == []
    assert issues == []


def test_missing_current_month_is_silently_skipped():
    from app.alert_engine import evaluate_inventory

    result, issues = evaluate_inventory([plan({"2026-09": 100})], [stock(10)], "2026-08")

    assert result == []
    assert issues == []
```

- [ ] **Step 2: Verify the changed test fails**

Run: `.\.venv\Scripts\python.exe -m pytest tests/test_alert_engine.py::test_missing_next_month_is_silently_skipped -v`

Expected: FAIL because `issues` contains `MISSING_MONTH_TARGET`.

- [ ] **Step 3: Remove missing-target issue creation**

Change the missing-period branch in `evaluate_inventory` to:

```python
if current_month not in plan.monthly_targets or following_month not in plan.monthly_targets:
    continue
```

- [ ] **Step 4: Verify all behavior**

Run: `.\.venv\Scripts\python.exe -m pytest -v`

Expected: all tests PASS with no new warnings beyond the existing sandbox cache warning.

- [ ] **Step 5: Commit the implementation**

```powershell
git add app/kingsoft_reader.py app/alert_engine.py tests/test_kingsoft_reader.py tests/test_alert_engine.py
git commit -m "fix: skip blank current inventory targets"
```

