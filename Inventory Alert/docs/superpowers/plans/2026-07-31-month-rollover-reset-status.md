# Month Rollover Status Reset Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reset every existing Feishu inventory alert to “待处理” and clear its completion time once per table when the managed month changes.

**Architecture:** Detect rollover from the existing managed current-month field before renaming it. On rollover, batch-update existing records first; only after all resets succeed may field renaming and the normal ASIN reconciliation continue.

**Tech Stack:** Python 3.12, httpx, pytest, Feishu Base v3 API

## Global Constraints

- Same-month runs preserve manual status, completion time, start time, and remarks.
- Rollover resets only status and completion time; start time and remarks remain untouched.
- Each of the three dataset tables detects rollover independently.
- Reset failure must prevent month-field renaming.

---

### Task 1: Detect Rollover and Reset Existing Records

**Files:**
- Modify: `app/feishu_base.py`
- Test: `tests/test_feishu_base.py`

**Interfaces:**
- Consumes: `ensure_inventory_base(metadata, current_month, next_month, table_name, workflow_suffix)`
- Produces: private rollover detection and batched record reset inside Base schema reconciliation

- [ ] Add an HTTP-level test whose table exposes `当前月计划（2026-07）`, run `ensure_inventory_base(..., "2026-08", "2026-09")`, and assert the records batch update containing only `处理状态: 待处理` and `处理完成时间: None` occurs before month-field `PUT` requests.
- [ ] Run that test and confirm it fails because no reset request exists.
- [ ] Implement strict managed-month extraction and paginated existing-record reset in batches of at most 200 before renaming month fields.
- [ ] Add same-month and newly-created-table cases asserting no reset request.
- [ ] Run `python -m pytest tests/test_feishu_base.py -q`.

### Task 2: Regression Verification

**Files:**
- Modify if necessary: `tests/test_feishu_base.py`

- [ ] Add a failure-order test: when reset returns an error, `ensure_inventory_base` raises and no month-field update is sent.
- [ ] Run the new test once failing if the behavior is not yet protected, then make the smallest correction.
- [ ] Run `python -m pytest tests/test_alert_engine.py tests/test_inventory_sync.py tests/test_feishu_base.py -q`.
- [ ] Run the complete suite with `python -m pytest -q`.
- [ ] Review `git diff --check` and commit the implementation.
