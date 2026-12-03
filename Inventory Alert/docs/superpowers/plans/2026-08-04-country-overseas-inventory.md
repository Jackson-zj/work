# Country Overseas Inventory Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Query and apply overseas inventory using country-specific warehouse IDs for US, DE, and UK.

**Architecture:** Keep inventory pagination and validation in `SaiheInventoryClient`, adding an explicit country argument that selects a fixed warehouse mapping. Partition selected Listing SKUs by dataset country in the multi-department orchestrator and pass each country's result into the existing evaluation function.

**Tech Stack:** Python 3.11+, httpx, pytest, existing inventory-alert domain models.

## Global Constraints

- US warehouse IDs are exactly `1005,3560`.
- UK warehouse ID is exactly `3567`.
- DE warehouse ID is exactly `963`.
- Do not change the support-stock formula or Listing country parser.
- Do not downgrade API or response errors to zero.

---

### Task 1: Country-aware inventory client

**Files:**
- Modify: `tests/test_saihe_inventory_client.py`
- Modify: `app/saihe_inventory_client.py`

**Interfaces:**
- Consumes: `get_inventory(client_skus: Collection[str], country: str)`
- Produces: `dict[str, Decimal]` for only the requested country's warehouses.

- [ ] Add a parameterized HTTP-level test that calls `get_inventory(["SKU-A"], country)` and expects `warehouseID` values `1005,3560`, `963`, and `3567` for US, DE, and UK.
- [ ] Run `python -m pytest tests/test_saihe_inventory_client.py -q` and confirm failure because the country argument is unsupported.
- [ ] Add `WAREHOUSE_IDS_BY_COUNTRY`, require a normalized supported country, and pass its warehouse IDs into every page request.
- [ ] Run `python -m pytest tests/test_saihe_inventory_client.py -q` and confirm all tests pass.

### Task 2: Partition multi-department inventory queries

**Files:**
- Modify: `tests/test_multi_department.py`
- Modify: `app/multi_department.py`

**Interfaces:**
- Consumes: preliminary evaluations grouped by dataset and `get_inventory(skus, country)`.
- Produces: per-dataset `dict[str, Decimal]` passed to `evaluate_inventory`.

- [ ] Change the fake inventory client test contract to record calls by country and return distinct literal inventory values for US, DE, and UK.
- [ ] Run `python -m pytest tests/test_multi_department.py -q` and confirm failure because orchestration still makes one unpartitioned call.
- [ ] Build country-specific SKU sets, query each non-empty set with its country, and pass only that country's result into final evaluation.
- [ ] Run `python -m pytest tests/test_multi_department.py tests/test_alert_engine.py -q` and confirm all tests pass.

### Task 3: Regression and report refresh

**Files:**
- Modify: `README.md`
- Modify outside project: temporary report scripts and workbook under the conversation visualization directory.

**Interfaces:**
- Consumes: the new `get_inventory(skus, country)` contract.
- Produces: refreshed inventory report with country-specific overseas totals.

- [ ] Update the documented warehouse mapping.
- [ ] Run `python -m pytest -q` and confirm the full suite passes.
- [ ] Update the temporary query script to request overseas inventory separately for US, DE, and UK.
- [ ] Rebuild the workbook and verify summary counts, representative rows, formula-error scan, and rendered layout.
