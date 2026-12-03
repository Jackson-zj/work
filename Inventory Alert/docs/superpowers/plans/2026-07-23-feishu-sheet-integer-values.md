# Feishu Sheet Integer Values Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Write all eight inventory quantity columns to Feishu as integer-valued JSON numbers using conventional half-up rounding.

**Architecture:** Convert `Decimal` quantities at the inventory-sheet row construction boundary, before the values reach the HTTP client. Keep text columns and tail-clearing empty strings unchanged, and leave inventory calculations and webhook formatting untouched.

**Tech Stack:** Python 3.11+, `decimal.Decimal`, `pytest`, `httpx`

## Global Constraints

- The first four columns remain strings: product, ASIN, custom SKU, and operator.
- The eight quantity columns are Python `int` values serialized as JSON numbers.
- Decimal values use `ROUND_HALF_UP`: `12.4 -> 12`, `12.5 -> 13`, and `12.6 -> 13`.
- Conversion affects only the Feishu sheet snapshot; alert calculations, shortage filtering, and webhook formatting remain unchanged.
- Header cells and empty strings used to clear stale rows remain strings.

---

### Task 1: Convert inventory sheet quantities to rounded integers

**Files:**
- Modify: `tests/test_feishu_sheet.py:1-66`
- Modify: `app/feishu_sheet.py:1-55,138-152`

**Interfaces:**
- Consumes: `InventoryEvaluation` quantity fields as `Decimal`.
- Produces: `build_inventory_sheet_values(...) -> list[list[str | int]]` and `_to_sheet_integer(value: Decimal) -> int`.

- [ ] **Step 1: Update the existing mapping assertion and add a failing rounding test**

Add `replace` to the test imports, change the existing expected quantity values from strings to integers, and add the following test:

```python
from dataclasses import replace


def test_build_inventory_sheet_values_writes_half_up_rounded_integers():
    from app.feishu_sheet import build_inventory_sheet_values

    value = evaluation()
    value = replace(
        value,
        listing=replace(
            value.listing,
            available_inventory=Decimal("0.4"),
            delivering=Decimal("0.5"),
            purchasing=Decimal("0.6"),
        ),
        current_target=Decimal("12.4"),
        next_target=Decimal("12.5"),
        required_stock=Decimal("12.6"),
        support_stock=Decimal("99.49"),
        shortage=Decimal("99.50"),
    )

    row = build_inventory_sheet_values([value])[1]

    assert row[:4] == ["商品名称", "B", "SKU-2", "张三"]
    assert row[4:] == [12, 13, 13, 0, 1, 1, 99, 100]
    assert all(type(cell) is int for cell in row[4:])
```

Change the existing assertion to:

```python
assert values[1][4:] == [100, 60, 160, 50, 20, 10, 80, 80]
```

- [ ] **Step 2: Run the focused tests and verify RED**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_feishu_sheet.py::test_build_inventory_sheet_values_has_twelve_columns_and_stable_order tests\test_feishu_sheet.py::test_build_inventory_sheet_values_writes_half_up_rounded_integers -q
```

Expected: both tests fail because quantity cells are currently formatted strings; the rounding test receives values such as `"12.4"` instead of integer `12`.

- [ ] **Step 3: Implement the minimal Decimal-to-int conversion**

In `app/feishu_sheet.py`, replace the notification formatter import with Decimal imports, define a cell alias and conversion helper, and use it for all eight quantities:

```python
from decimal import Decimal, ROUND_HALF_UP


SheetCell = str | int


def _to_sheet_integer(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
```

Change the builder signature to:

```python
) -> list[list[SheetCell]]:
```

Replace each `format_quantity(...)` call in the row builder with `_to_sheet_integer(...)`. Update `replace_inventory_rows` and `_write_rows` row annotations from `list[list[str]]` to `list[list[SheetCell]]`. Do not change header construction, stale-row clearing, alert calculations, or notifier formatting.

- [ ] **Step 4: Run the focused tests and verify GREEN**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_feishu_sheet.py::test_build_inventory_sheet_values_has_twelve_columns_and_stable_order tests\test_feishu_sheet.py::test_build_inventory_sheet_values_writes_half_up_rounded_integers -q
```

Expected: `2 passed`.

- [ ] **Step 5: Run the complete Feishu sheet test module**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_feishu_sheet.py -q
```

Expected: all tests in `tests/test_feishu_sheet.py` pass.

- [ ] **Step 6: Run the full regression suite**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Expected: the complete test suite passes without errors or warnings caused by this change.

- [ ] **Step 7: Review the diff and commit only the implementation files**

Run:

```powershell
git diff --check
git diff -- app/feishu_sheet.py tests/test_feishu_sheet.py
git add app/feishu_sheet.py tests/test_feishu_sheet.py
git commit -m "fix: write inventory quantities as integers"
```

Expected: the commit contains only the integer sheet-value implementation and its tests; unrelated pre-existing worktree changes remain untouched.

