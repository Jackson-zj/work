# SKU Aggregation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Aggregate mapped size variants into one inventory evaluation while querying every member ASIN.

**Architecture:** Preserve source SKU on plans, parse the mapping workbook in a focused module, build per-dataset aggregate groups before external queries, then merge member evaluations under the mapped target metadata. Existing unmapped products retain their current path.

**Tech Stack:** Python 3.11, dataclasses, openpyxl, pytest.

## Global Constraints

- Empty mapped-member plan cells count as zero.
- A group is active when any member has a positive three-month plan; every member ASIN is then queried.
- Display ASIN, SKU, product name, and operator come from the mapped target row.
- Aggregation never crosses dataset/country boundaries.
- Preserve all unrelated uncommitted workspace changes.

---

### Task 1: Mapping and plan-group domain

**Files:** Create `app/sku_aggregation.py`; modify `app/models.py`; test `tests/test_sku_aggregation.py`.

- [x] Write failing tests for workbook parsing, group activation, zero-filled plans, target metadata, missing target, and conflicting mappings.
- [x] Run the focused tests and verify feature-related failures.
- [x] Implement immutable group types plus mapping parsing/group construction.
- [x] Run the focused tests to green and refactor without changing behavior.

### Task 2: Preserve source SKU and blank-plan semantics

**Files:** Modify `app/kingsoft_reader.py`; test `tests/test_kingsoft_reader.py`.

- [x] Write failing reader tests proving custom SKU is retained and mapped-member blank month cells become zero-capable input.
- [x] Verify failures, implement the minimal reader changes, then rerun to green.

### Task 3: Aggregate inventory evaluation

**Files:** Modify `app/alert_engine.py`; test `tests/test_alert_engine.py`.

- [x] Write failing tests proving member plans, Listing inventory, transit, overseas inventory, and sales sum into one target evaluation.
- [x] Verify failures, implement group evaluation with existing forecast rules, then rerun to green.

### Task 4: Multi-department query orchestration

**Files:** Modify `app/config.py`, `.env.example`, `app/multi_department.py`; test `tests/test_config.py`, `tests/test_multi_department.py`.

- [x] Write failing tests proving A1/A2/A3 all reach Listing and sales calls when only A1 has plan, and output uses A2 metadata.
- [x] Verify failures, add the configurable mapping path and wire grouping before external calls.
- [x] Rerun focused tests and the full suite; update `README.md` with mapping behavior and configuration.
