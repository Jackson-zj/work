# High Velocity Expert Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build, evaluate, save and serve a soft-gated high-velocity sales expert for horizons 1–3.

**Architecture:** A base Tweedie regressor and target-weighted expert share the same as-of feature schema. A binary LightGBM gate estimates the probability of target sales above 20, and selected strength/power parameters convert that probability into a continuous blend weight.

**Tech Stack:** Python, pandas, NumPy, LightGBM, unittest.

**Spec:** `docs/superpowers/specs/2026-09-28-high-velocity-expert-design.md`

## Global Constraints

- Route only with features known at prediction time; support horizons 1–3 only.
- Select on origins 2025-06, 2025-08, 2025-11 and 2026-02; use 2026-05 only as a reused comparison.
- Publish a nonzero expert blend only when it improves 21+ WAPE in at least three selection folds and pooled overall WAPE degrades by at most 0.5 percentage points.
- Preserve input order, clip predictions to zero, save schemas and verify model reload.

## Review Focus

- Gate probabilities outside 0–1 are clipped before blending.
- Strength zero reproduces the base prediction exactly.
- Unknown categories remain valid missing values under saved schemas.
- Invalid horizons fail before model loading.
- An unsafe candidate cannot pass the overall WAPE guardrail.

---

### Task 1: Expert inference and selection primitives

**Files:** Create `high_velocity_expert.py`; create `test_high_velocity_expert.py`.

**Interfaces:** Produce `blend_predictions`, `business_metrics`, `select_blend`, and `predict_high_velocity_expert`.

- [ ] Write tests for blending boundaries, zero strength, guardrail/fold selection, horizon rejection and saved-model reload; run them and observe the expected missing-module failures.
- [ ] Implement the minimal primitives and inference loader; rerun the focused tests to green.
- [ ] Commit the focused implementation and tests.

### Task 2: Rolling training and artifact generation

**Files:** Create `train_high_velocity_expert.py`; extend `test_high_velocity_expert.py`.

**Interfaces:** Consume Task 1 primitives; produce the three saved models, metadata, fold predictions, evaluation, report and verification files.

- [ ] Add failing tests for target weights, strict temporal splits, gate labels and candidate selection.
- [ ] Implement rolling base/expert/gate training, four-fold selection, reused holdout reporting and full-data refit.
- [ ] Run focused tests and a small smoke training; commit when both pass.

### Task 3: Prediction entrypoint and full validation

**Files:** Modify `predict_sales.py`, `README_sales_model.md`; extend `test_high_velocity_expert.py`.

**Interfaces:** Route metadata type `high_velocity_expert` through the existing CLI.

- [ ] Add a failing routing test, implement lazy routing, and run focused tests.
- [ ] Run the complete unit suite and full rolling training.
- [ ] Inspect overall, 21+, 101+, horizon and fold metrics; verify reload equality and document whether a nonzero blend satisfied release gates.
- [ ] Commit only files belonging to this feature, leaving unrelated working-tree changes untouched.
