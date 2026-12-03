# Horizon-Grouped LightGBM Implementation Plan

**Goal:** Train, evaluate, save, and serve three LightGBM models for horizons 1–2, 3–4, and 5–6 months.

**Architecture:** Keep the current single-model artifacts unchanged. Add a grouped trainer that independently tunes each horizon group, then writes a root routing manifest and three compatible model directories. Extend inference to route rows by prediction horizon and restore original row order.

**Tech Stack:** Python, pandas, NumPy, LightGBM, Optuna, unittest.

**Spec:** User-approved design in the 2026-09-21 conversation; existing baseline design at `docs/superpowers/specs/2026-09-17-lightgbm-sales-design.md`.

## Global Constraints

- Features remain the approved 16 columns; asin, 自定义sku, 当前年月 are excluded and 目标月销量 is the label.
- Groups are exactly 1–2, 3–4, and 5–6 months.
- Tune each group independently with 30 trials at 2025-06 and 2025-08; the 2026-02 set is a historical comparison, not an untouched test.
- Preserve `outputs/lightgbm_sales/`; write new artifacts to `outputs/lightgbm_sales_by_horizon/`.
- Train final models on all rows belonging to each group and route prediction from the saved manifest.

## Review Focus

- Horizons 1, 2, 3, 4, 5, 6 route to the correct model and preserve row order.
- Horizons outside 1–6, fractional horizons, nulls, and numeric strings are rejected consistently.
- Each group trains only on its own horizons in tuning, historical comparison, and final fit.
- Category schemas are group-specific and unknown categories remain missing at inference.
- Combined metrics reconcile exactly with saved row-level predictions.

### Task 1: Horizon routing contract

**Files:** Modify `sales_model.py`; modify `test_sales_model.py`.

- [ ] Add failing tests for boundary routing, malformed horizons, and grouped prediction row ordering.
- [ ] Run the focused tests and confirm failure because grouped routing is absent.
- [ ] Implement `horizon_group`, `route_horizons`, and `predict_grouped` using real saved LightGBM models.
- [ ] Run focused and full unit tests.

### Task 2: Grouped trainer and artifacts

**Files:** Create `train_sales_model_by_horizon.py`; modify `README_sales_model.md`.

- [ ] Add a smoke integration test that trains all three groups and invokes grouped inference.
- [ ] Implement independent tuning, historical comparison, final refit, reports, and manifest.
- [ ] Run smoke training and verify saved/reloaded predictions match.
- [ ] Run 30 trials for each group and produce final artifacts.

### Task 3: Final verification

**Files:** Verify all changed code and `outputs/lightgbm_sales_by_horizon/`.

- [ ] Run the full unit suite.
- [ ] Reconcile combined and per-group metrics from saved predictions.
- [ ] Compare grouped versus single-model historical results.
- [ ] Run label-free inference through the three-model router.
- [ ] Obtain independent code review and address material findings.

No git commits are included because this workspace is not a Git repository.

## Completion Record

- Task 1 complete: horizon boundaries, malformed inputs, and position routing covered by tests.
- Task 2 complete: three groups independently completed 30 Optuna trials, historical comparison, full refit, saved artifacts, and label-free inference.
- Task 3 complete: combined metrics reconciled, 22-test suite passed before review, reviewer found no data contamination or time leakage. Important recovery finding fixed with versioned staging, run status, verified atomic route publication, and in-memory versus loaded prediction comparison. Post-fix smoke publication passed.
- Result: grouped historical WAPE 52.12% versus single-model 51.72%; keep the original single model as the current performance baseline.
