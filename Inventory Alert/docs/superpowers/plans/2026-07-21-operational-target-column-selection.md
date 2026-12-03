# Operational Target Column Selection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the workbook reader load `2026-08` through `2026-12` quantities exclusively from the “运营目标” column group.

**Architecture:** Extend the existing two-row header discovery in `KingsoftWorkbookReader` so the field-header row is interpreted within the boundary established by its preceding group-header row. Map August through December by their positions in the twelve-month “运营目标” group, with explicit validation that tolerates Excel collapsing numeric `2026.10` to `2026.1`.

**Tech Stack:** Python 3.11+, openpyxl 3.1+, pytest 8+

## Global Constraints

- Read only the `2026.8` through `2026.12` monthly quantities beneath the “运营目标” group on the “总表” worksheet.
- Never fall back to identically named months under “目标”, “运营目标销售额”, or another group.
- Preserve product-field discovery, decimal validation, duplicate consolidation, conflict reporting, inventory formulas, and notification behavior.
- Treat a missing, duplicate, truncated, or invalid “运营目标” group as a source-structure failure using `SourceReadError`.
- Interpret the tenth position in the twelve-month group as October while accepting either normalized `2026-01` or `2026-10`, because Excel loses the trailing zero in numeric `2026.10`.

---

### Task 1: Select monthly quantities within the “运营目标” group

**Files:**
- Modify: `tests/test_kingsoft_reader.py`
- Modify: `app/kingsoft_reader.py:75-90`

**Interfaces:**
- Consumes: `KingsoftWorkbookReader.load_sales_plan(path: Path) -> tuple[list[SalesPlan], list[DataIssue]]`, an openpyxl worksheet with a group row immediately above its field-header row, and `normalize_month_header(value: object) -> str | None`.
- Produces: `KingsoftWorkbookReader._find_headers(sheet) -> tuple[int, dict[str, int], dict[str, int]]`, where the month mapping contains exactly `2026-08` through `2026-12` and points only into “运营目标”.

- [ ] **Step 1: Update the workbook test fixture to represent the real two-row, twelve-month header**

Replace the single-row `HEADERS` fixture and direct five-value test rows in `tests/test_kingsoft_reader.py` with helpers that create a twelve-month “运营目标” group:

```python
CORE_HEADERS = ["自定义SKU", "ASIN", "运营", "产品中文名称"]
MONTH_HEADERS = [2026.1, 2026.2, 2026.3, 2026.4, 2026.5, 2026.6,
                 2026.7, 2026.8, 2026.9, 2026.10, 2026.11, 2026.12]
HEADERS = [*CORE_HEADERS, *MONTH_HEADERS]


def target_row(sku, asin, operator, product_name, targets):
    return [sku, asin, operator, product_name, *([None] * 7), *targets]


def make_workbook(tmp_path: Path, rows: list[list[object]]) -> Path:
    book = Workbook()
    sheet = book.active
    sheet.title = "总表"
    sheet.append(["说明"])
    sheet.append([None] * len(CORE_HEADERS) + ["运营目标"])
    sheet.append(HEADERS)
    for row in rows:
        sheet.append(row)
    path = tmp_path / "plan.xlsx"
    book.save(path)
    return path
```

Update existing fixture calls so each product row uses `target_row(...)`. Their source rows move down by one because of the new group row, so update the equal-duplicate assertion to:

```python
assert plans[0].source_rows == (4, 5)
```

In `test_reader_uses_named_total_sheet_instead_of_active_sheet`, construct the named sheet with the same two-row header:

```python
total.append([None] * len(CORE_HEADERS) + ["运营目标"])
total.append(HEADERS)
total.append(target_row(
    "WD0000008", "B0192VWSSY", "沈澄", "48片叠叠高",
    [20986, 13491, 11242.5, 13491, 13491],
))
```

- [ ] **Step 2: Add a regression test with three duplicate month groups**

Add the following test to `tests/test_kingsoft_reader.py`:

```python
def test_reader_uses_months_under_operational_target_group(tmp_path):
    from app.kingsoft_reader import KingsoftWorkbookReader

    book = Workbook()
    sheet = book.active
    sheet.title = "总表"
    group_row = [None] * len(CORE_HEADERS)
    for title in ("目标", "运营目标", "运营目标销售额"):
        group_row.extend([title, *([None] * 11)])
    sheet.append(group_row)
    sheet.append([*CORE_HEADERS, *MONTH_HEADERS, *MONTH_HEADERS, *MONTH_HEADERS])
    sheet.append([
        "WD0000008", "B0192VWSSY", "沈澄", "48片叠叠高",
        *range(101, 113),
        *range(201, 213),
        *range(301, 313),
    ])
    path = tmp_path / "plan.xlsx"
    book.save(path)

    plans, issues = KingsoftWorkbookReader().load_sales_plan(path)

    assert issues == []
    assert dict(plans[0].monthly_targets) == {
        "2026-08": Decimal("208"),
        "2026-09": Decimal("209"),
        "2026-10": Decimal("210"),
        "2026-11": Decimal("211"),
        "2026-12": Decimal("212"),
    }
```

Add `from decimal import Decimal` at the top of the test file.

- [ ] **Step 3: Add a regression test for a missing “运营目标” group**

Add the following test:

```python
def test_reader_reports_missing_operational_target_group(tmp_path):
    import pytest
    from app.kingsoft_reader import KingsoftWorkbookReader, SourceReadError

    book = Workbook()
    sheet = book.active
    sheet.title = "总表"
    sheet.append([None] * len(CORE_HEADERS) + ["目标"])
    sheet.append(HEADERS)
    path = tmp_path / "plan.xlsx"
    book.save(path)

    with pytest.raises(SourceReadError, match="运营目标"):
        KingsoftWorkbookReader().load_sales_plan(path)
```

- [ ] **Step 4: Run the focused tests and verify the new behavior fails for the expected reason**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_kingsoft_reader.py -v
```

Expected: the new group-selection test fails because the current dictionary comprehension searches the entire header row and selects the final duplicate month columns; the missing-group test fails because the current reader does not require “运营目标”. Existing fixture-based tests may also fail until group-aware discovery is implemented.

- [ ] **Step 5: Implement group-aware header discovery**

Replace `KingsoftWorkbookReader._find_headers` in `app/kingsoft_reader.py` with:

```python
def _find_headers(self, sheet):
    rows = list(sheet.iter_rows(max_row=20, values_only=True))
    for row_number, row in enumerate(rows, start=1):
        values = [str(value or "").strip() for value in row]
        if not all(header in values for header in self.required_headers):
            continue
        if row_number == 1:
            raise SourceReadError("计划表字段标题上方缺少分组标题")

        columns = {header: values.index(header) for header in self.required_headers}
        group_row = rows[row_number - 2]
        group_values = [str(value or "").strip() for value in group_row]
        group_starts = [
            index for index, value in enumerate(group_values)
            if value == "运营目标"
        ]
        if len(group_starts) != 1:
            raise SourceReadError("计划表必须且只能包含一个“运营目标”分组")

        group_start = group_starts[0]
        group_end = next(
            (index for index in range(group_start + 1, len(group_values))
             if group_values[index]),
            len(row),
        )
        month_indexes = {
            f"2026-{month:02d}": group_start + month - 1
            for month in range(8, 13)
        }
        if group_end - group_start < 12 or month_indexes["2026-12"] >= len(row):
            raise SourceReadError("“运营目标”分组缺少2026年8月至12月的月份列")

        for month in (8, 9, 11, 12):
            key = f"2026-{month:02d}"
            if normalize_month_header(row[month_indexes[key]]) != key:
                raise SourceReadError("“运营目标”分组的月份顺序不正确")
        october_header = normalize_month_header(row[month_indexes["2026-10"]])
        if october_header not in {"2026-01", "2026-10"}:
            raise SourceReadError("“运营目标”分组的十月列不正确")

        return row_number, columns, month_indexes
    raise SourceReadError("未找到计划表字段标题")
```

- [ ] **Step 6: Run the focused reader tests and verify they pass**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_kingsoft_reader.py -v
```

Expected: all tests in `tests/test_kingsoft_reader.py` pass, including exact selection of values `208` through `212` from “运营目标” and rejection of a workbook without that group.

- [ ] **Step 7: Run the complete regression suite**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

Expected: all tests pass. The existing `.pytest_cache` permission warning may remain and does not indicate a product failure.

- [ ] **Step 8: Inspect the final patch and commit only the reader change**

Run:

```powershell
git diff --check
git diff -- app/kingsoft_reader.py tests/test_kingsoft_reader.py
git status --short
git add -- app/kingsoft_reader.py tests/test_kingsoft_reader.py
git commit -m "fix: select plans from operational target columns"
```

Expected: the diff contains only the scoped reader and test changes for this task; pre-existing unrelated working-tree changes remain uncommitted.
