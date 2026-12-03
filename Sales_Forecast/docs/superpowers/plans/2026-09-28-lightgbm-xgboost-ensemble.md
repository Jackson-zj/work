# LightGBM XGBoost Ensemble Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build and validate a guarded LightGBM high-velocity plus XGBoost ensemble for 1–3 month sales forecasts.

**Architecture:** Generate strictly out-of-fold component predictions on four time origins, select convex XGBoost weights by horizon and gate-probability band with hierarchical fallback, then refit both components on all data. Persist both model families, schemas, the gate and the weight table behind one inference entrypoint.

**Tech Stack:** Python 3.13, pandas, NumPy, LightGBM, XGBoost, unittest.

**Spec:** `docs/superpowers/specs/2026-09-28-lightgbm-xgboost-ensemble-design.md`

## Global Constraints

- Use the 26 prediction-time features from `outputs/feature_training_1_3_20260922/training.csv`.
- Select weights only from 2025-06, 2025-08, 2025-11 and 2026-02 strict rolling folds.
- Treat 2026-05 as reused historical comparison only.
- Support integer horizons 1, 2 and 3; clip final predictions to zero.
- Fall back to zero XGBoost weight if no nonzero candidate passes all release guards.

## Review Focus

- Unknown categorical values must remain valid missing codes in each component schema.
- Missing or unsupported horizons must fail before model loading.
- Empty or undersized probability bands must follow horizon then global fallback.
- Weight lookup must preserve original input row order.
- Reloaded ensemble predictions must match predictions made before saving.

---

### Task 1: Fusion core and inference

**Files:**
- Create: `tree_ensemble.py`
- Create: `test_tree_ensemble.py`

**Interfaces:**
- Produces: `blend_predictions(lightgbm, xgboost, weights)`, `weight_keys(frame, gate_probability)`, `select_weight_table(predictions)`, and `predict_tree_ensemble(frame, model_dir, return_components=False)`.
- Consumes: LightGBM expert helpers and XGBoost stable encoding.

- [ ] Write failing tests for convex bounds, row-order weight lookup, hierarchical fallback, guard rejection, horizon validation, unknown categories and saved-model reload.
- [ ] Run `python -m unittest test_tree_ensemble -v`; expect failures because `tree_ensemble` does not exist.
- [ ] Implement the minimal fusion, selection and inference functions.
- [ ] Re-run focused tests and the full suite; expect all pass.
- [ ] Commit `feat: add guarded tree ensemble inference`.

### Task 2: Rolling training and artifact production

**Files:**
- Create: `train_tree_ensemble.py`
- Modify: `test_tree_ensemble.py`

**Interfaces:**
- Consumes: Task 1 weight selection and inference; existing strict split and high-velocity LightGBM fitting; formal XGBoost parameters.
- Produces: `outputs/lightgbm_xgboost_ensemble_1_3_20260928/` with component models, metadata, weight table, aligned predictions, report and verification.

- [ ] Add failing tests for same-feature component fitting, strict split and persisted artifact contract.
- [ ] Run focused tests; expect the training helpers to be missing.
- [ ] Implement four-fold component training, global/horizon/band selection, 2026-05 reused comparison, full refit and reload verification.
- [ ] Run a smoke training job and focused tests; expect a nonempty valid artifact directory and all tests pass.
- [ ] Run the formal training job and record release metrics.
- [ ] Commit `feat: train lightgbm xgboost ensemble`.

### Task 3: Production routing and documentation

**Files:**
- Modify: `predict_sales.py`
- Modify: `README_sales_model.md`
- Modify: `test_tree_ensemble.py`

**Interfaces:**
- Consumes: Task 1 `predict_tree_ensemble` and Task 2 model directory.
- Produces: lazy routing for `model_type == lightgbm_xgboost_ensemble` and user commands.

- [ ] Add a failing route test.
- [ ] Run the route test; expect the new model type to be rejected.
- [ ] Add lazy routing and concise training/prediction documentation.
- [ ] Run focused tests, full unittest discovery, compile checks and model reload verification; expect all pass.
- [ ] Commit `feat: route lightgbm xgboost ensemble predictions`.
