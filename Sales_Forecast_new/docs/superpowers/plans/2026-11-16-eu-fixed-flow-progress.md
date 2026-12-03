# Execution ledger — plan: 2026-11-16-eu-fixed-flow.md

- User authorized continental Europe aggregation and fixed traffic experiment explicitly.
- Ruling: aggregate ASIN+SKU+region, US/UK separate, continental DE/FR/ES/IT/NL combined DE — matches legacy comparison grain — cross-store errors may cancel, so show same-label reaggregation ablation.
- Ruling: strict aggregate Sessions completeness — unknown member Sessions cannot be zero-filled against all member units — more groups require flagged sales fallback.
- Ruling: apply identical missing/zero origin routing to fixed and learned controls, and retain raw learned predictions — isolates routing from traffic estimator — zero_hold assumes no unannounced restart.
- Ruling: fixed 4 rule families and core-only models with unchanged shallow parameters — bounded, interpretable experiment — not a search for globally best model.
- Ruling: reuse prior validation/test origin protocol, label historical test reuse explicitly — no new unseen holdout available — results are exploratory, require forward validation.
- Tests: 5 aggregation/rule/routing cases RED→GREEN; 2 selection/comparable-pool cases RED→GREEN. Full suite 26/26.
- Full experiment launched with raw source hashes verified and separate output/data/model directory.
- Full experiment complete: 90 fits, 9 final models, 36,179 test rows and 7,398 final forecast rows; 149.85 seconds. Three training CSVs independently counted: each 78,732 rows, 131 columns.
- Frozen rules: h1 seasonal__model_cvr; h2/h3 median3__model_cvr. Historical test WAPE 44.77%/53.51%/56.53%, Bias -7.63%/-11.07%/-13.08%.
- Final independent review: no Critical; Important partial missing units triggered conservation assertion; Minor omitted orchestration in cache hash. No leakage or rule-selection errors identified.
- Final: fixed partial-unit conservation — test_partial_units_stay_unknown_but_observed_units_are_conserved RED→GREEN; preserve units_observed, keep incomplete labels NaN, audit known contributions in incomplete groups.
- Final: Ruling: regrade cache omission to Important — future training cutoff changes must invalidate cached fits — hashing run.py may cause extra retraining on harmless orchestration edits, preferable to stale predictions.
- Final: fixed orchestration cache dependency — test_training_orchestration_change_invalidates_experiment_cache RED→GREEN. Suite 28/28.
- Final: Ruling: no retraining for current-data-equivalent review fixes — all original aggregate columns and origin features verified unchanged, all 9 reloaded models match every final prediction exactly — future partial-label handling has only synthetic regression evidence until such data arrives.
- Final verification: source hashes and original source-snapshot fingerprint checked; 90 label cutoffs valid; all overall WAPE/Bias independently recalculated; final keys, 3 target dates and component products checked. post_review_verification.json records proof.
- Deferred minors: none. Declined-to-judge boundaries retained: absent source members, potential Sessions duplication across sellers, zero-flow restarts and historical-test reuse. Final completed outputs independently verified by primary agent.
