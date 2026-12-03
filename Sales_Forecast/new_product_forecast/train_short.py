"""Train and evaluate forecasts for the next three calendar months."""

import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from .train import SALES_JOIN, baseline, load_snapshot, month_offset, months_after, write
from .report import write_report
from .training import (
    METRICS, add_sales_features, count_rows, fit, future_sales_rows, predict, score,
)


HORIZON = 3
METHODS = ("ridge", "tree")
COUNT_KEYS = ["类目", "上架月"]
BATCH_KEYS = ["类目", "首次上架月"]
TOTALS = {metric: f"批次{metric}" for metric in METRICS}


def short_sales_rows(categories, origin):
    end = month_offset(origin, HORIZON)
    return future_sales_rows(categories, months_after(origin, end), end)


def attach_labels(rows, labels, counts):
    actual_counts = counts[COUNT_KEYS + ["款数"]].rename(columns={"上架月": "首次上架月"})
    result = rows.merge(labels, on=SALES_JOIN, how="left", validate="one_to_one")
    result = result.merge(actual_counts, on=BATCH_KEYS, validate="many_to_one")
    zero = result["款数"].eq(0)
    for metric in METRICS:
        available = result[f"{metric}_n"]
        total = result[metric] * available
        result[TOTALS[metric]] = total.where(available.eq(result["款数"])).mask(zero, 0)
    return result


def datasets(history, labels, launch_cutoff, sales_cutoff, gap):
    counts, sales = [], []
    origins = pd.period_range("2024-06", month_offset(launch_cutoff, -1), freq="M").astype(str)
    for origin in origins:
        end = min(launch_cutoff, month_offset(origin, HORIZON))
        count = count_rows(history, origin, months_after(origin, end))
        counts.append(count)
        if origin < sales_cutoff:
            rows = short_sales_rows(count["类目"].unique(), origin)
            rows = rows[rows["年月"].le(sales_cutoff)]
            features = add_sales_features(rows, labels, origin, month_offset(origin, -gap))
            sales.append(attach_labels(features, labels, count))
    if not counts or not sales:
        raise ValueError("Insufficient verified launch and sales history")
    return pd.concat(counts, ignore_index=True), pd.concat(sales, ignore_index=True)


def fit_candidates(counts, sales):
    count_models = {method: fit(counts, "款数", method) for method in METHODS}
    sales_models = {}
    for currency, group in sales.groupby("币种"):
        for method in METHODS:
            for metric in METRICS:
                single = group.drop(columns=list(TOTALS.values()))
                direct = group.drop(columns=[*METRICS, *(f"{name}_n" for name in METRICS)])
                direct = direct.rename(columns={total: metric for metric, total in TOTALS.items()})
                sales_models[currency, metric, f"{method}_two_stage"] = fit(single, metric, method)
                sales_models[currency, metric, f"{method}_direct"] = fit(direct, metric, method)
    return count_models, sales_models


def forecast_candidates(models, counts, sales, formula):
    count_models, sales_models = models
    formula_count, formula_sales = formula
    plan = counts[COUNT_KEYS].merge(formula_count, on=COUNT_KEYS, validate="one_to_one")
    plan = plan.rename(columns={"预计款数": "formula"})
    for method, fitted in count_models.items():
        plan[method] = predict(fitted, counts)
    projection = sales[SALES_JOIN + ["horizon"]].merge(
        formula_sales, on=SALES_JOIN, how="left", validate="one_to_one"
    )
    projection = projection.merge(
        plan.rename(columns={"上架月": "首次上架月"}), on=BATCH_KEYS, validate="many_to_one"
    )
    # Keep the same row order as the feature frame for model predictions.
    result = {}
    for metric in METRICS:
        formula_count = projection["formula"]
        metric_predictions = pd.DataFrame({
            "formula": (projection[f"单款{metric}"] * formula_count).mask(formula_count.eq(0), 0)
        })
        for currency, group in sales.groupby("币种"):
            for method in METHODS:
                for approach in ("two_stage", "direct"):
                    name = f"{method}_{approach}"
                    values = predict(sales_models.get((currency, metric, name)), group)
                    if approach == "two_stage":
                        expected = projection.loc[group.index, method]
                        values = (values * expected).mask(expected.eq(0), 0)
                    metric_predictions.loc[group.index, name] = values
        result[metric] = metric_predictions
    return plan, result


def detail_rows(count, sales, plan, projections, phase, origin):
    count_keys = count[COUNT_KEYS + ["horizon"]].rename(columns={"上架月": "target"})
    count_keys["上架月"] = count_keys["target"]
    records = [
        count_keys.assign(metric="款数", currency="", site="", actual=count["款数"],
                          method=method, forecast=plan[method])
        for method in ("formula", *METHODS)
    ]
    keys = sales[SALES_JOIN + ["horizon"]].rename(columns={
        "首次上架月": "上架月", "年月": "target", "币种": "currency", "站点": "site",
    })
    for metric, projection in projections.items():
        for method in projection:
            records.append(keys.assign(metric=metric, actual=sales[TOTALS[metric]],
                                       forecast=projection[method], method=method))
    return pd.concat(records, ignore_index=True).assign(phase=phase, origin=origin)


def evaluate(history, panel, counts, sales, labels, sales_cutoff, gap):
    hold = month_offset(sales_cutoff, -HORIZON)
    records = []
    for origin in pd.period_range("2025-06", hold, freq="M").astype(str):
        print(f"Backtesting {origin}", flush=True)
        sales_origin = month_offset(origin, -gap)
        future = months_after(origin, month_offset(origin, HORIZON))
        count_test = counts[counts["origin"].eq(origin)].reset_index(drop=True)
        sales_test = sales[sales["origin"].eq(origin)].reset_index(drop=True)
        models = fit_candidates(counts[counts["上架月"].le(origin)],
                                sales[sales["年月"].le(sales_origin)])
        formula = baseline(history, panel, origin, sales_origin, future)
        plan, projections = forecast_candidates(models, count_test, sales_test, formula)
        phase = "holdout" if origin == hold else "validation"
        detail = detail_rows(count_test, sales_test, plan, projections, phase, origin)
        if phase == "validation":
            # Holdout target months never participate in model selection.
            detail = detail[detail["target"].le(hold)]
        records.append(detail)
    if not records:
        raise ValueError("Insufficient history for three-month rolling evaluation")
    return pd.concat(records, ignore_index=True)


def common_actuals(detail):
    keys = ["phase", "origin", "metric", "currency", "类目", "site", "上架月", "target"]
    forecasts = detail.groupby(keys, dropna=False)["forecast"].transform("count")
    required = np.where(detail["metric"].eq("款数"), 1 + len(METHODS), 1 + 2 * len(METHODS))
    return detail[detail["actual"].notna() & forecasts.eq(required)]


def summarize(detail, keys):
    records = []
    for key, group in detail.groupby(keys, dropna=False):
        records.append(dict(zip(keys, key), **score(group["actual"], group["forecast"])))
    return pd.DataFrame(records)


def select_methods(summary):
    validation = summary[summary["phase"].eq("validation")].dropna(subset=["WAPE"])
    winners = {}
    for (metric, currency), group in validation.groupby(["metric", "currency"]):
        best = group.sort_values(["WAPE", "method"]).iloc[0]
        winners[metric, currency] = best["method"]
    return winners


def export_predictions(bundle, history, panel, labels, output):
    origin, sales_origin = bundle["launch_cutoff"], bundle["sales_cutoff"]
    future = months_after(origin, month_offset(origin, HORIZON))
    counts = count_rows(history, origin, future).drop(columns="款数")
    rows = short_sales_rows(counts["类目"].unique(), origin)
    sales = add_sales_features(rows, labels, origin, sales_origin)
    formula = baseline(history, panel, origin, sales_origin, future)
    plan, projections = forecast_candidates(bundle["models"], counts, sales, formula)
    winners = bundle["selected_methods"]
    count_method = winners.get(("款数", ""), "formula")
    plan["预计款数"] = plan[count_method]
    plan["方法"] = count_method
    projection = sales[SALES_JOIN + ["horizon"]].copy()
    for metric, alternatives in projections.items():
        for currency, subset in projection.groupby("币种"):
            method = winners.get((metric, currency), "formula")
            projection.loc[subset.index, f"预测{metric}"] = alternatives.loc[subset.index, method]
            projection.loc[subset.index, f"{metric}方法"] = method
    projection = projection.merge(
        plan[COUNT_KEYS + ["预计款数"]].rename(columns={"上架月": "首次上架月"}),
        on=BATCH_KEYS, validate="many_to_one",
    )
    write(plan, output / "launch_plan.csv")
    write(plan.groupby("上架月", as_index=False)["预计款数"].sum(), output / "monthly_launches.csv")
    write(projection, output / "batch_sales.csv")
    metrics = [f"预测{metric}" for metric in METRICS]
    for keys, filename in [
        (["首次上架月", "年月", "币种"], "batch_sales_by_currency.csv"),
        (["年月", "币种"], "monthly_sales.csv"),
    ]:
        write(projection.groupby(keys)[metrics].sum(min_count=1).reset_index(), output / filename)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--output", required=True)
    parser.add_argument("--previous-report", type=Path, help="Prior training output for paired comparison")
    parser.add_argument("--previous-method", default="tree", help="Prior candidate method to compare")
    parser.add_argument("--launch-through", default="2026-09")
    parser.add_argument("--sales-through", default="2026-08")
    parser.add_argument("--products")
    parser.add_argument("--monthly")
    args = parser.parse_args()
    launch_cutoff, sales_cutoff = args.launch_through, args.sales_through
    gap = (pd.Period(launch_cutoff, freq="M") - pd.Period(sales_cutoff, freq="M")).n
    products, history, panel, labels = load_snapshot(args)
    output = Path(args.output)
    output.mkdir(parents=True)
    counts, sales = datasets(history, labels, launch_cutoff, sales_cutoff, gap)
    write(counts, output / "count_training.csv")
    write(sales, output / "sales_training.csv")
    detail = evaluate(history, panel, counts, sales, labels, sales_cutoff, gap)
    write(detail, output / "backtest_detail.csv")
    common = common_actuals(detail)
    keys = ["phase", "method", "metric", "currency"]
    write(summarize(common, keys), output / "backtest_summary.csv")
    write(summarize(common, keys + ["horizon"]), output / "backtest_by_horizon.csv")
    monthly = common.groupby(keys + ["origin", "target"], as_index=False)[["actual", "forecast"]].sum()
    write(monthly, output / "backtest_monthly_detail.csv")
    monthly_summary = summarize(monthly, keys)
    write(monthly_summary, output / "backtest_monthly_summary.csv")
    winners = select_methods(monthly_summary)
    bundle = dict(models=fit_candidates(counts, sales), selected_methods=winners,
                  launch_cutoff=launch_cutoff, sales_cutoff=sales_cutoff, horizon=HORIZON)
    joblib.dump(bundle, output / "model.joblib")
    audit = dict(
        launch_cutoff=launch_cutoff, sales_cutoff=sales_cutoff, sales_gap=gap, horizon=HORIZON,
        holdout_origin=month_offset(sales_cutoff, -HORIZON), count_rows=len(counts),
        sales_rows=len(sales), undated_styles=products.loc[
            products["首次上架月"].isna(), "研发款ID"
        ].nunique(),
        batch_labels={metric: int(sales[target].notna().sum()) for metric, target in TOTALS.items()},
        comparable_backtest_rows=int(len(common)),
        selected_methods=[dict(metric=metric, currency=currency, method=method)
                          for (metric, currency), method in winners.items()],
    )
    (output / "audit.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
    export_predictions(bundle, history, panel, labels, output)
    write_report(output, args.previous_report, args.previous_method)


if __name__ == "__main__":
    main()
