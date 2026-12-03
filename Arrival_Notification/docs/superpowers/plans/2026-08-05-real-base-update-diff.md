# Real Base Update Diff Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Only submit Base updates when Saihe-owned fields changed, and log the affected order and field names.

**Architecture:** Keep `ChangeSet.update` as the complete target `BaseRecord` list consumed by the existing writer. Add an `update_fields` mapping to `ChangeSet`; `plan_base_changes()` will compare an explicit tuple of Saihe-owned attributes, skip no-op records, and populate this mapping for real updates. The CLI will emit one safe detail log per real update before applying the existing change set.

**Tech Stack:** Python 3.13, dataclasses, pytest, standard-library logging.

## Global Constraints

- Compare only system order number, order description, operator, add time, and update time.
- Preserve Base-owned status, handled time, and user note.
- Never log old or new field values.
- Do not change create, delete, duplicate cleanup, inventory evaluation, or Base schema behavior.

---

### Task 1: Filter No-op Updates and Describe Real Diffs

**Files:**
- Modify: `src/arrival_notification/reconcile.py:6-55`
- Test: `tests/test_feishu.py`

**Interfaces:**
- Consumes: `BaseRecord`, `OrderDetail`, and `plan_base_changes(ready_orders, existing, duplicate_records=())`.
- Produces: `ChangeSet.update_fields: dict[str, tuple[str, ...]]`, keyed by order code; `ChangeSet.update` contains only records with real Saihe-owned field changes.

- [ ] **Step 1: Write failing tests for no-op filtering and one-field differences**

Add these tests after `test_diff_preserves_user_fields_and_deletes_pending_only`:

```python
def test_diff_skips_existing_record_when_saihe_fields_are_unchanged():
    current = BaseRecord(
        "rec_KEEP", "KEEP", "desc", "A", NOW, NOW,
        "已处理", NOW, "keep me",
    )

    changes = plan_base_changes({"KEEP": order("KEEP")}, {"KEEP": current})

    assert changes.update == []
    assert changes.update_fields == {}


def test_diff_reports_changed_saihe_fields_and_preserves_user_fields():
    current = BaseRecord(
        "rec_KEEP", "KEEP", "old description", "A", NOW, NOW,
        "已处理", NOW, "keep me",
    )

    changes = plan_base_changes({"KEEP": order("KEEP")}, {"KEEP": current})

    assert len(changes.update) == 1
    assert changes.update[0].status == "已处理"
    assert changes.update[0].handled_at == NOW
    assert changes.update[0].user_note == "keep me"
    assert changes.update_fields == {"KEEP": ("订单备注",)}
```

The first test catches reintroduction of unconditional updates. The second catches omission of a changed source field, incorrect field labeling, or loss of user-owned data.

- [ ] **Step 2: Run the two tests and verify RED**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_feishu.py::test_diff_skips_existing_record_when_saihe_fields_are_unchanged tests\test_feishu.py::test_diff_reports_changed_saihe_fields_and_preserves_user_fields -q
```

Expected: both tests fail because existing records are currently updated unconditionally and `ChangeSet` has no `update_fields` attribute.

- [ ] **Step 3: Add explicit source-field comparison and minimal `ChangeSet` metadata**

Change `ChangeSet` and add the comparison definition:

```python
@dataclass(frozen=True)
class ChangeSet:
    create: list[BaseRecord]
    update: list[BaseRecord]
    delete: list[BaseRecord]
    update_fields: dict[str, tuple[str, ...]]


_SAIHE_FIELDS = (
    ("order_code", "系统订单号"),
    ("description", "订单备注"),
    ("operator", "运营"),
    ("add_time", "建单时间"),
    ("update_time", "修改时间"),
)
```

Replace the unconditional update branch in `plan_base_changes()` with:

```python
    create, update = [], []
    update_fields: dict[str, tuple[str, ...]] = {}
    for code, order in sorted(ready_orders.items()):
        current = existing.get(code)
        target = _convert(order, current)
        if current is None:
            create.append(target)
            continue
        changed = tuple(
            label for attribute, label in _SAIHE_FIELDS
            if getattr(current, attribute) != getattr(target, attribute)
        )
        if changed:
            update.append(target)
            update_fields[code] = changed
```

Return `ChangeSet(create, update, delete, update_fields)` after the existing delete and duplicate cleanup logic.

Update the existing fake in `tests/test_cli.py` to pass an empty mapping until Task 2 adds a real update fixture:

```python
return ChangeSet([object()] * 8, [], list(duplicates), {})
```

- [ ] **Step 4: Run the focused reconcile tests and verify GREEN**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_feishu.py -q
```

Expected: all tests in `tests/test_feishu.py` pass. Existing assertions that expected unconditional updates may need to assert an empty update list when their source fields are identical; do not weaken create/delete/duplicate assertions.

- [ ] **Step 5: Commit the reconciliation behavior**

```powershell
git add src/arrival_notification/reconcile.py tests/test_feishu.py
git commit -m "fix: skip unchanged base records"
```

### Task 2: Log Real Update Field Names

**Files:**
- Modify: `src/arrival_notification/cli.py:105-108`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `ChangeSet.update_fields` from Task 1.
- Produces: one INFO message per real update using `表格记录待更新 order_code=%s fields=%s`, followed by the existing aggregate change-plan message.

- [ ] **Step 1: Write a failing CLI logging test**

Extend `test_execute_logs_run_stages_and_aggregate_counts`. In its `fake_plan`, return one real update row plus field metadata:

```python
        changed = table_record("rec_changed", "KEEP")
        return ChangeSet(
            [object()] * 8,
            [changed],
            list(duplicates),
            {"KEEP": ("订单备注",)},
        )
```

Change the aggregate assertion to `create=8 update=1 delete=2`, then add:

```python
assert "表格记录待更新 order_code=KEEP fields=订单备注" in log_text
assert "UNCHANGED" not in log_text
```

The no-op filtering behavior itself remains covered at the real planner boundary in Task 1; this CLI test verifies that only entries present in `ChangeSet.update` and `update_fields` become detail messages.

- [ ] **Step 2: Run the focused logging test and verify RED**

Run the exact test selected or added in Step 1:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_cli.py -q
```

Expected: the new detail-log assertion fails because `execute()` currently logs only aggregate counts.

- [ ] **Step 3: Emit safe update details before the aggregate plan log**

Immediately before the existing `表格变更计划` log in `execute()`, add:

```python
        for row in changes.update:
            logger.info(
                "表格记录待更新 order_code=%s fields=%s",
                row.order_code,
                ",".join(changes.update_fields[row.order_code]),
            )
```

Do not log `description`, operator names, timestamps, notes, or old/new values.

- [ ] **Step 4: Run CLI tests and then the full suite**

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_cli.py -q
.\.venv\Scripts\python.exe -m pytest -q
git diff --check
```

Expected: all tests pass, the full suite reports zero failures, and `git diff --check` reports no whitespace errors.

- [ ] **Step 5: Commit the logging behavior**

```powershell
git add src/arrival_notification/cli.py tests/test_cli.py
git commit -m "feat: log real base update fields"
```

### Task 3: Verify the Original Production Symptom

**Files:**
- No code changes expected.

**Interfaces:**
- Consumes: the real Saihe and Base read paths plus the completed `plan_base_changes()` implementation.
- Produces: verification evidence that the four previously unchanged records no longer enter `update`.

- [ ] **Step 1: Run the application planning path without applying changes**

Use a read-only Python command that loads the current repository, Base records, and Saihe order details for the four known order codes, then calls `plan_base_changes()` and prints only order codes and changed field names. Do not call `LarkCli.apply_changes()`.

Expected: the four unchanged order codes are absent from `changes.update_fields`.

- [ ] **Step 2: Re-run the full automated verification**

```powershell
.\.venv\Scripts\python.exe -m pytest -q
git diff --check
```

Expected: zero test failures and no whitespace errors.
