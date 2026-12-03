# Three-Month Inventory Plan Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Extend inventory alerts, stockout forecasting, Feishu outputs, and processing states to the confirmed three-month design.

**Architecture:** Extend the immutable evaluation model with a third month, then carry that value through calculation, forecasting, synchronization, and presentation. Preserve existing Feishu field/workflow identities while updating their names and accepted option values.

**Tech Stack:** Python 3, dataclasses, Decimal, pytest, Feishu Base API.

## Global Constraints

- Preserve the user's unrelated whitespace change in `app/feishu_base.py`.
- Implement behavior test-first and verify each new test fails for the intended missing behavior before production edits.
- Do not overwrite user-maintained status, completion time, or remark values during inventory synchronization.

---

### Task 1: Three-month evaluation and stockout forecast

**Files:** `tests/test_alert_engine.py`, `tests/test_stockout_forecast.py`, `app/models.py`, `app/alert_engine.py`, `app/stockout_forecast.py`

- [x] Add failing tests for third-month requirement/shortage, missing third-month skip, third-month depletion, horizon coverage, and year rollover.
- [x] Run focused tests and confirm failures are caused by the missing third-month behavior.
- [x] Add `following_month`, `following_target`, and third-month forecast input; compute three-month required stock.
- [x] Run focused tests to green and refactor month iteration only if it reduces duplication.

### Task 2: Feishu Base schema and workflows

**Files:** `tests/test_feishu_base.py`, `tests/test_inventory_sync.py`, `app/feishu_base.py`, `app/inventory_sync.py`, `app/state_store.py`

- [x] Add failing tests for the third plan field, three-month total, field ordering/renaming, sync payload, and new status/workflow values.
- [x] Run focused tests and confirm expected failures.
- [x] Extend metadata/schema resolution without changing existing field identities; update workflow triggers to “已采购” and “不补货”.
- [x] Run focused tests to green while preserving manually maintained fields.

### Task 3: Compatibility outputs and final verification

**Files:** `tests/test_feishu_sheet.py`, `tests/test_notifier.py`, related main-flow tests, `app/feishu_sheet.py`, `app/notifier.py`

- [x] Add failing tests for third-month spreadsheet and notification output.
- [x] Run focused tests and confirm expected failures.
- [x] Add the third-month values and rename the total label consistently.
- [x] Run focused tests, then the complete test suite and repository diff checks.
