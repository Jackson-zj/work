"""Write a reproducible Markdown report from new-product training artifacts."""

import argparse
import json
from pathlib import Path

import pandas as pd

from .training import score


PHASES = {"validation": "滚动验证", "holdout": "最终留出",
          "long_horizon_diagnostic": "远期诊断"}
METHODS = {
    "formula": "现行公式", "ridge": "Ridge", "tree": "LightGBM",
    "tree_without_recent": "LightGBM（去近期特征）",
    "ridge_direct": "Ridge（直接）", "ridge_two_stage": "Ridge（两阶段）",
    "tree_direct": "LightGBM（直接）", "tree_two_stage": "LightGBM（两阶段）",
}


def number(value, fmt=",.2f"):
    return format(value, fmt) if pd.notna(value) else "—"


def table(summary, selected, baseline_method="formula", baseline_label="现行公式"):
    lines = [
        f"| 阶段 | 指标 | 币种 | 方法 | 样本数 | 实际合计 | WAPE | MAE | Bias | WAPE 对{baseline_label}（百分点） |",
        "| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    keys = ["phase", "metric", "currency"]
    for key, group in summary.groupby(keys, sort=False):
        phase, metric, currency = key
        base = group.loc[group["method"].eq(baseline_method), "WAPE"]
        baseline = base.iloc[0] if len(base) else float("nan")
        for row in group.sort_values("WAPE").to_dict("records"):
            method = METHODS.get(row["method"], row["method"])
            if row["method"] == selected.get((metric, currency)):
                method = f"**{method}（本次采用）**"
            delta = (row["WAPE"] - baseline) * 100
            lines.append(
                f'| {PHASES.get(phase, phase)} | {metric} | {currency or "—"} | '
                f'{method} | {row["rows"]:,} | {number(row["actual"])} | '
                f'{number(row["WAPE"], ".1%")} | {number(row["MAE"])} | '
                f'{number(row["bias"], "+,.2f")} | {number(delta, "+.2f")} |'
            )
    return lines


def compare_previous(output, previous, selected, previous_method):
    keys = ["origin", "target", "上架月", "类目", "site", "metric", "currency"]
    current = pd.read_csv(output / "backtest_detail.csv").fillna({"currency": "", "site": ""})
    old = pd.read_csv(previous / "backtest_detail.csv").fillna({"currency": "", "site": ""})
    old = old[old["method"].eq(previous_method)]
    current = current[current["phase"].eq("holdout")]
    pairs = []
    for (metric, currency), frame in current.groupby(["metric", "currency"]):
        method = selected.get((metric, currency), "formula")
        matched = frame.loc[frame["method"].eq(method), keys + ["actual", "forecast"]].merge(
            old[keys + ["actual", "forecast"]], on=keys, suffixes=("", "_old"),
            validate="one_to_one",
        )
        matched = matched.dropna(subset=["actual", "actual_old", "forecast", "forecast_old"])
        matched = matched[matched["actual"].sub(matched["actual_old"]).abs().le(1e-8)]
        if matched.empty:
            continue
        for name, forecast in [(method, "forecast"), (f"历史 {previous_method}", "forecast_old")]:
            pairs.append(dict(phase="holdout", metric=metric, currency=currency, method=name,
                              **score(matched["actual"], matched[forecast])))
    lines = [
        "## 与历史训练版本对比", "",
        f"历史版本为 `{previous.name}`，对照方法为 `{previous_method}`。"
        "按同一起点、目标月、批次、类目、站点和指标匹配，并要求实际值一致。"
        "以下为明细粒度的配对结果。", "",
    ]
    return lines + (table(pd.DataFrame(pairs), selected, f"历史 {previous_method}", "历史方法") if pairs else ["没有可配对的留出样本。"])


def write_report(output, previous=None, previous_method="tree"):
    audit = json.loads((output / "audit.json").read_text(encoding="utf-8"))
    short = audit.get("horizon") == 3
    selected = {(row["metric"], row["currency"]): row["method"]
                for row in audit.get("selected_methods", [])}
    summary = pd.read_csv(output / "backtest_summary.csv").fillna({"currency": ""})
    if not short:
        selected = {(row.metric, row.currency): "tree" for row in summary.itertuples()}
    scope = "三个月新品预测" if short else "长窗新品预测"
    lines = [
        f"# {scope}模型训练报告", "",
        f"版本 `{output.name}`。上架记录截至 **{audit['launch_cutoff']}**，"
        f"可靠销售截至 **{audit['sales_cutoff']}**。", "",
        "## 训练数据与方法", "",
        f"- 款数训练集 **{audit['count_rows']:,} 行**，销售训练集 **{audit['sales_rows']:,} 行**。"
        "同一实际月份可在多个预测起点产生训练行。",
        f"- 缺首次上架日期的研发款 **{audit['undated_styles']:,} 款**。"
        "款数按首次上架研发款跨站去重，销售额按本币计算。",
    ]
    if short:
        batch = audit["batch_labels"]
        lines += [
            f"- 完整批次标签包括销量 **{batch['销量']:,} 行**和销售额 **{batch['销售额']:,} 行**。"
            "确认零上新的批次记零，缺失标签按指标留空。",
            "- 每个起点覆盖第 1–3 个月，销售窗口包含 3、2、1 个贡献月。"
            "训练比较 Ridge 与 LightGBM 的直接预测和两阶段预测。",
            f"- 按早期滚动验证的月度 WAPE 逐指标和币种选型。"
            f"最终留出起点为 **{audit['holdout_origin']}**，留出期覆盖随后三个月。",
        ]
    else:
        lines += ["- 比较现行公式、Ridge、LightGBM 及移除近期特征的 LightGBM。"
                  "销量和销售额使用预计款数乘以单款预测。本版导出完整特征的 LightGBM。"]
    lines += [
        "", "## 回测口径", "",
        "- WAPE 为绝对误差之和除以实际绝对值之和。MAE 为平均绝对误差。"
        "Bias 为预测合计减实际合计，正值表示高估，负值表示低估。",
        "- 方法间使用共同有效样本。明细以类目月份或类目、站点、上架批次和销售月计。"
        "月度指标先汇总可比较明细。WAPE 差值为负表示误差降低。",
        "- 当前快照可能包含类目或站点的事后回填，按币种评价销售额。",
    ]
    if short:
        monthly = pd.read_csv(output / "backtest_monthly_summary.csv").fillna({"currency": ""})
        lines += ["", "## 月度汇总回测", ""] + table(monthly, selected)
    lines += ["", "## 明细回测", ""] + table(summary, selected)
    if previous is not None:
        lines += [""] + compare_previous(output, previous, selected, previous_method)
    lines += [
        "", "## 产物", "",
        "- [数据审计](audit.json) · [款数训练集](count_training.csv) · [销售训练集](sales_training.csv)",
        "- [按预测距离回测](backtest_by_horizon.csv) · [逐行回测](backtest_detail.csv)",
        "- [上新计划](launch_plan.csv) · [批次销售](batch_sales.csv) · [月度销售](monthly_sales.csv) · [模型](model.joblib)",
    ]
    (output / "model_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--previous-method", default="tree")
    args = parser.parse_args()
    write_report(args.output, args.previous, args.previous_method)


if __name__ == "__main__":
    main()
