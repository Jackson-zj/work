# Sales Feature Optimization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build leakage-safe historical features and compare 1—3 month candidates with the incumbent on fixed temporal folds.

**Architecture:** Keep the raw workbook and incumbent artifacts immutable. Add an as-of feature builder and a separate experiment runner; use shared evaluation code and write versioned outputs.

**Tech Stack:** Python, pandas, LightGBM, pytest, openpyxl read-only.

**Spec:** `docs/superpowers/specs/2026-09-22-sales-feature-optimization-design.md`

## Global Constraints

- Train only horizons 1—3; no feature after the forecast origin.
- Keep missing values distinct from real zero; never call month-end stock a confirmed stockout.
- Do not change the default serving model unless the fixed holdout and key segments improve.

## Review Focus

- Cross-year same-month lag must use the prior year, never the target month.
- Missing historical months must remain missing, not zero.
- Historical month-end inventory must not leak the target-month balance.
- Duplicate product keys must fail rather than silently multiply rows.
- Training targets must precede each validation origin.

---

### Task 1: Historical feature builder

**Files:** Create `historical_features.py`; test `test_historical_features.py`.

**Interfaces:** `augment_asof(training: DataFrame, monthly: DataFrame) -> DataFrame` adds origin-safe rolling features to existing rows.

- [ ] Write tests for lag-12, zero streak, volatility, missingness, inventory and future-value invariance; run to see expected failure.
- [ ] Implement the minimum builder; run focused and full tests.

### Task 2: Candidate evaluation

**Files:** Create `evaluate_feature_candidates.py`; test `test_evaluate_feature_candidates.py`.

**Interfaces:** `evaluate(data, feature_sets, cutoffs, holdout) -> reports` with strict matched rows and temporal splits.

- [ ] Test temporal boundaries, matching and metric aggregation; observe failure.
- [ ] Implement baseline and staged feature sets, reports and model artifacts; run tests.

### Task 3: Source audit and experimental run

**Files:** Create `audit_source_features.py`; test `test_audit_source_features.py`; write versioned `outputs/...` results.

- [ ] Test monthly source-column mapping and missing-vs-zero behavior; observe failure.
- [ ] Audit monthly returns, advertising and storage costs without silently incorporating unreliable fields.
- [ ] Run historical comparison, staged experiments and holdout; report segment metrics and decision.
