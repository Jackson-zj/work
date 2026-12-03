# New Product Forecast Implementation Plan
> Use superpowers:executing-plans inline. User approved design and waived plan confirmation.
Goal: reproducible category/month launch and sales forecast with lifecycle transitions and rolling versions.
Architecture: isolated Python module, read-only source extraction, historical cohort/count models, CSV/Excel reporting.
Spec: ../specs/2026-11-17-new-product-forecast-design.md
Constraints: no source/old forecast changes; local currencies separate; missing values remain missing; chronological backtests; months 0–2 new, 3+ mature.
- [x] Task 1: test-first canonical launch identities, category fallback, missing-data treatment and lifecycle boundary; extract audited source panel including missing-category products.
- [x] Task 2: test-first seasonal/trend launch counts and cohort sales curves; select method by time backtests, report empirical uncertainty and coverage.
- [x] Task 3: build 2027 monthly launch plan, bridge cohorts, mature/new totals and source reconciliation; implement immutable version + prior-version comparison and actual replacement.
- [x] Task 4: run tests/backtests/reconciliation; create readable Excel and methodology report; independent final review.
Review focus: future-data leakage, repeated SKUs/sites, missing launch/sales, month-3 transitions, bridge-cohort and rolling double counting.
