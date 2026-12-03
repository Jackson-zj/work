"""Train, backtest and predict future launch batches from the rolling snapshot."""

import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from .core import canonical_products, cohort_panel, launch_history, project_cohorts, round_launch_plan
from .models import count_models, curve_models
from .report import write_report
from .training import (
    METRICS, SALES_KEYS, add_sales_features, count_rows, fit, future_sales_rows,
    predict, sales_labels, score,
)


METHODS = ("ridge", "tree", "tree_without_recent")
HORIZON = 15
SALES_JOIN = SALES_KEYS + ["首次上架月", "年月"]


def month_offset(month, offset):
    return str(pd.Period(month, freq="M") + offset)


def months_after(origin, end):
    return pd.period_range(month_offset(origin, 1), end, freq="M").astype(str).tolist()


def datasets(history, labels, launch_cutoff, sales_cutoff):
    gap = (pd.Period(launch_cutoff, freq="M") - pd.Period(sales_cutoff, freq="M")).n
    count_frames, sales_frames = [], []
    for start in pd.period_range("2024-06", month_offset(launch_cutoff, -1), freq="M").astype(str):
        end = month_offset(start, HORIZON)
        count_frames.append(count_rows(history, start, months_after(start, min(end, launch_cutoff))))
        sales = labels[labels["首次上架月"].gt(start) & labels["年月"].le(end)]
        if not sales.empty:
            sales_frames.append(add_sales_features(sales, labels, start, month_offset(start, -gap)))
    if not count_frames or not sales_frames:
        raise ValueError("Insufficient verified launch and sales history")
    return pd.concat(count_frames, ignore_index=True), pd.concat(sales_frames, ignore_index=True)


def fit_models(count, sales, method):
    models = {"款数": fit(count, "款数", method)}
    for currency, subset in sales.groupby("币种"):
        for metric in METRICS:
            models[currency, metric] = fit(subset, metric, method)
    return models


def estimates(models, count, sales):
    counts = count[["类目", "上架月"]].assign(预计款数=predict(models.get("款数"), count))
    result = sales[SALES_JOIN].copy()
    for currency, subset in sales.groupby("币种"):
        for metric in METRICS:
            result.loc[subset.index, f"单款{metric}"] = predict(models.get((currency, metric)), subset)
    return counts, result


def baseline(history, panel, origin, sales_origin, future):
    plan, *_ = count_models(history, origin, future)
    mode, *_ = curve_models(panel, sales_origin)
    prediction = project_cohorts(plan, panel, sales_origin, future, mode)
    return plan[["类目", "上架月", "预计款数"]], prediction.rename(columns={
        "上架月": "首次上架月", "目标年月": "年月", "单款月销量": "单款销量",
        "单款月销售额": "单款销售额",
    })[SALES_JOIN + ["单款销量", "单款销售额"]]


def evaluate(history, panel, counts, sales, labels, launch_cutoff, sales_cutoff):
    gap = (pd.Period(launch_cutoff, freq="M") - pd.Period(sales_cutoff, freq="M")).n
    hold = month_offset(sales_cutoff, -3)
    records = []
    for origin in pd.period_range("2025-06", hold, freq="M").astype(str):
        print(f"Backtesting {origin}", flush=True)
        sales_origin = month_offset(origin, -gap)
        future = months_after(origin, min(launch_cutoff, month_offset(origin, HORIZON)))
        count_test = counts[counts["origin"].eq(origin)]
        observed_end = min(sales_cutoff, future[-1])
        observed_launches = [month for month in future if month <= observed_end]
        rows = future_sales_rows(count_test["类目"].unique(), observed_launches, observed_end)
        sales_test = add_sales_features(rows, labels, origin, sales_origin).merge(
            labels, on=SALES_JOIN, how="left", validate="one_to_one"
        )
        count_train = counts[counts["上架月"].le(origin)]
        sales_train = sales[sales["年月"].le(sales_origin)]
        candidates = {"formula": baseline(history, panel, origin, sales_origin, future)}
        for method in METHODS:
            candidates[method] = estimates(fit_models(count_train, sales_train, method), count_test, sales_test)
        actual_counts = count_test[["类目", "上架月", "款数", "horizon"]]
        actual_sales = sales_test[SALES_JOIN + ["horizon", "rows", *METRICS,
                                                    *(f"{metric}_n" for metric in METRICS)]]
        phase = "holdout" if origin == hold else "validation"
        for method, (plan, projection) in candidates.items():
            batch_counts = actual_counts.merge(plan, on=["类目", "上架月"], validate="one_to_one")
            count_detail = batch_counts.assign(metric="款数", currency="", actual=batch_counts["款数"],
                                               forecast=batch_counts["预计款数"], oracle=np.nan, age_band="")
            batch_sales = actual_sales.merge(projection, on=SALES_JOIN, validate="one_to_one")
            batch_sales = batch_sales.merge(
                batch_counts.rename(columns={"上架月": "首次上架月"})[
                    ["类目", "首次上架月", "预计款数", "款数"]
                ], on=["类目", "首次上架月"], validate="many_to_one"
            )
            records.append(count_detail[["类目", "horizon", "metric", "currency", "actual",
                                         "forecast", "oracle", "age_band", "上架月"]].assign(
                                             site="", method=method, phase=phase, origin=origin,
                                             target=count_detail["上架月"]))
            for metric in METRICS:
                zero = batch_sales["款数"].eq(0)
                complete = zero | batch_sales[f"{metric}_n"].eq(batch_sales["款数"])
                actual = (batch_sales[metric] * batch_sales["款数"]).mask(zero, 0).where(complete)
                records.append(batch_sales[["类目", "horizon"]].assign(
                    metric=metric, currency=batch_sales["币种"], site=batch_sales["站点"],
                    上架月=batch_sales["首次上架月"],
                    target=batch_sales["年月"],
                    age_band=np.where(batch_sales["月龄"].lt(3), "0-2", "3+"),
                    actual=actual,
                    forecast=batch_sales[f"单款{metric}"] * batch_sales["预计款数"],
                    oracle=batch_sales[f"单款{metric}"] * batch_sales["款数"],
                    method=method, phase=phase, origin=origin,
                ))
    result = pd.concat(records, ignore_index=True)
    # Earlier origins can forecast holdout months too. Keep those results for
    # horizon diagnostics without mixing them into the model-selection period.
    overlap = result["phase"].eq("validation") & result["target"].gt(hold)
    result.loc[overlap, "phase"] = "long_horizon_diagnostic"
    return result


def summarize(detail, dimensions):
    index = detail.columns.difference(["forecast", "oracle", "method"])
    matching = [name for name in index if name != "actual"]
    # Require coverage from every candidate for a paired comparison.
    coverage = detail.groupby(matching, dropna=False)["forecast"].transform("count")
    comparable = detail[coverage.eq(len(METHODS) + 1)].copy()
    output = []
    for key, group in comparable.groupby(dimensions, dropna=False):
        stats = score(group["actual"], group["forecast"])
        stats["oracle_WAPE"] = score(group["actual"], group["oracle"])["WAPE"]
        output.append(dict(zip(dimensions, key), **stats))
    return pd.DataFrame(output)


def export_prediction(bundle, history, labels, launch_cutoff, sales_cutoff, year, output):
    future = months_after(launch_cutoff, f"{year}-12")
    if not future or len(future) > HORIZON:
        raise ValueError(f"Target year must end within {HORIZON} months after launch cutoff")
    counts = count_rows(history, launch_cutoff, future)
    rows = future_sales_rows(counts["类目"].unique(), future, future[-1])
    sales = add_sales_features(rows, labels, launch_cutoff, sales_cutoff)
    plan, projection = estimates(bundle["models"], counts, sales)
    plan = round_launch_plan(plan)
    projection = projection.merge(
        plan.rename(columns={"上架月": "首次上架月"}), on=["类目", "首次上架月"],
        validate="many_to_one",
    )
    for metric in METRICS:
        projection[f"预测{metric}"] = projection[f"单款{metric}"] * projection["预计款数"]
    projection["生命周期"] = np.where(projection["月龄"].lt(3), "新品", "成熟产品")
    projection = projection[projection["年月"].str.startswith(f"{year}-")]
    write(plan, output / "launch_plan.csv")
    write(projection, output / "batch_sales.csv")
    totals = projection.groupby(["类目", "站点", "币种", "年月", "生命周期"])[
        ["预测销量", "预测销售额"]
    ].sum(min_count=1)
    write(totals.reset_index(), output / "monthly_sales.csv")
    annual = projection.groupby(["类目", "站点", "币种", "生命周期"])[
        ["预测销量", "预测销售额"]
    ].sum(min_count=1)
    write(annual.reset_index(), output / "annual_sales.csv")


def write(frame, path):
    frame.to_csv(path, index=False, encoding="utf-8-sig")


def load_snapshot(args):
    root = Path(args.root)
    cache = root / "outputs/new_product_forecast_cache"
    launch_cutoff, sales_cutoff = args.launch_through, args.sales_through
    if sales_cutoff > launch_cutoff:
        raise ValueError("Reliable sales cutoff cannot exceed launch cutoff")
    if (not args.products and launch_cutoff > "2026-09") or (not args.monthly and sales_cutoff > "2026-08"):
        raise ValueError("Later cutoffs require refreshed source CSVs")
    keys = ["asin", "自定义sku", "站点"]
    types = dict.fromkeys(keys, str)
    products = (canonical_products(pd.read_csv(args.products, dtype=types))
                if args.products else pd.read_pickle(cache / "products.pkl"))
    monthly = (pd.read_csv(args.monthly, dtype=types)
               if args.monthly else pd.read_pickle(cache / "monthly.pkl"))
    if monthly["年月"].max() < sales_cutoff or monthly.duplicated(keys + ["年月"]).any():
        raise ValueError("Actuals lack requested coverage or have duplicate product-month keys")
    products = products[products["首次上架月"].isna() | products["首次上架月"].le(launch_cutoff)]
    history = launch_history(products, launch_cutoff)
    panel = cohort_panel(products, monthly, sales_cutoff)
    labels = sales_labels(panel)
    return products, history, panel, labels


def run(args):
    launch_cutoff, sales_cutoff = args.launch_through, args.sales_through
    products, history, panel, labels = load_snapshot(args)
    output = Path(args.output)
    if args.model:
        bundle = joblib.load(args.model)
        if bundle["launch_cutoff"] > launch_cutoff or bundle["sales_cutoff"] > sales_cutoff:
            raise ValueError("Saved model was trained with data after the requested cutoffs")
        output.mkdir(parents=True)
    else:
        output.mkdir(parents=True)
        counts, sales = datasets(history, labels, launch_cutoff, sales_cutoff)
        write(counts, output / "count_training.csv")
        write(sales, output / "sales_training.csv")
        detail = evaluate(history, panel, counts, sales, labels, launch_cutoff, sales_cutoff)
        write(detail, output / "backtest_detail.csv")
        dimensions = ["phase", "method", "metric", "currency"]
        write(summarize(detail, dimensions), output / "backtest_summary.csv")
        write(summarize(detail, dimensions + ["site", "age_band", "horizon"]),
              output / "backtest_by_horizon.csv")
        write(summarize(detail, dimensions + ["类目", "age_band"]), output / "backtest_by_category.csv")
        bundle = dict(models=fit_models(counts, sales, "tree"), launch_cutoff=launch_cutoff,
                      sales_cutoff=sales_cutoff, method="tree")
        joblib.dump(bundle, output / "model.joblib")
        audit = dict(
            launch_cutoff=launch_cutoff, sales_cutoff=sales_cutoff,
            count_rows=len(counts), sales_rows=len(sales), panel_rows=len(panel),
            undated_styles=products.loc[products["首次上架月"].isna(), "研发款ID"].nunique(),
            structural_zeros=int(panel["结构性未铺站"].sum()),
            missing={metric: int(panel[metric].isna().sum()) for metric in METRICS},
            snapshot_note="Current product mapping cannot reproduce historical snapshot revisions.",
        )
        (output / "audit.json").write_text(json.dumps(audit, indent=2, ensure_ascii=False), encoding="utf-8")
    export_prediction(bundle, history, labels, launch_cutoff, sales_cutoff, args.year, output)
    if not args.model:
        write_report(output, args.previous_report, args.previous_method)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--output", required=True)
    parser.add_argument("--previous-report", type=Path, help="Prior training output for paired comparison")
    parser.add_argument("--previous-method", default="tree", help="Prior candidate method to compare")
    parser.add_argument("--launch-through", default="2026-09")
    parser.add_argument("--sales-through", default="2026-08")
    parser.add_argument("--year", type=int, default=2027)
    parser.add_argument("--products", help="Refreshed product mapping CSV")
    parser.add_argument("--monthly", help="Refreshed sales actuals CSV")
    parser.add_argument("--model", help="Previously trained model.joblib for prediction only")
    run(parser.parse_args())


if __name__ == "__main__":
    main()
