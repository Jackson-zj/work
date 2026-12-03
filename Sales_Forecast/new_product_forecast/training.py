"""Point-in-time features for the two-stage new-product forecast."""

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from sklearn.compose import ColumnTransformer
from sklearn.dummy import DummyRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from .core import SITE_CURRENCIES


METRICS = ("销量", "销售额")
SALES_KEYS = ["类目", "站点", "币种", "月龄"]
CATEGORIES = ["类目", "站点"]
RECENT_WINDOWS = (3, 6, 12)


def count_rows(history, origin, targets):
    calendar = pd.Period(origin, freq="M")
    data = history.pivot(index="类目", columns="上架月", values="款数")
    observed = data.loc[:, data.columns <= origin]
    features = pd.DataFrame(index=observed.index)
    for lag in (1, 2, 3, 6, 12):
        values = observed.get(str(calendar - lag + 1), np.nan)
        features[f"lag_{lag}"] = values
    for window in RECENT_WINDOWS:
        features[f"mean_{window}"] = observed.iloc[:, -window:].mean(axis=1)
    features["change_3"] = features["mean_3"] - observed.iloc[:, -6:-3].mean(axis=1)
    features["all_category_mean_3"] = features["mean_3"].sum()
    rows = []
    for target in targets:
        date = pd.Period(target, freq="M")
        same = observed.loc[:, observed.columns.str.endswith(target[-2:])]
        rows.append(features.assign(
            origin=origin, 上架月=target, month=date.month, horizon=(date - calendar).n,
            same_month=same.iloc[:, -1] if same.shape[1] else np.nan,
            same_month_mean=same.mean(axis=1), 款数=data.get(target, np.nan),
        ).reset_index())
    return pd.concat(rows, ignore_index=True)


def sales_labels(panel):
    data = panel.copy()
    groups = data.groupby(SALES_KEYS + ["首次上架月", "年月"], observed=True)
    labels = groups[list(METRICS)].mean()
    for metric in METRICS:
        labels[f"{metric}_n"] = groups[metric].count()
    labels["rows"] = groups.size()
    data["listed"] = ~data["结构性未铺站"]
    labels["listed"] = groups["listed"].sum()
    return labels.reset_index()


def add_sales_features(rows, labels, origin, sales_cutoff):
    """Each feature uses completed sales months on or before sales_cutoff."""
    frame = rows.copy()
    frame["origin"] = origin
    frame["sales_cutoff"] = sales_cutoff
    sales_dates = pd.PeriodIndex(frame["年月"], freq="M")
    launch_dates = pd.PeriodIndex(frame["首次上架月"], freq="M")
    frame["month"] = sales_dates.month
    frame["quarter"] = launch_dates.quarter
    frame["horizon"] = sales_dates.asi8 - pd.Period(origin, freq="M").ordinal
    observed = labels[labels["年月"].le(sales_cutoff)]
    for window in (0, *RECENT_WINDOWS):
        past = observed
        if window:
            past = observed[observed["年月"].gt(str(pd.Period(sales_cutoff, freq="M") - window))]
        summaries = past[SALES_KEYS + ["rows", "listed"]].copy()
        for metric in METRICS:
            summaries[f"{metric}_total"] = past[metric] * past[f"{metric}_n"]
            summaries[f"{metric}_n"] = past[f"{metric}_n"]
        summaries = summaries.groupby(SALES_KEYS, observed=True).sum()
        suffix = f"recent_{window}" if window else "historical"
        features = pd.DataFrame(index=summaries.index)
        features[f"listed_{suffix}"] = summaries["listed"] / summaries["rows"]
        for metric in METRICS:
            count = summaries[f"{metric}_n"]
            features[f"{metric}_mean_{suffix}"] = summaries[f"{metric}_total"] / count.replace(0, np.nan)
            features[f"{metric}_support_{suffix}"] = count
        frame = frame.merge(features.reset_index(), on=SALES_KEYS, how="left", validate="many_to_one")
    return frame


def future_sales_rows(categories, launches, end):
    rows = []
    for launch in launches:
        for age, month in enumerate(pd.period_range(launch, end, freq="M").astype(str)):
            rows.extend(
                (category, site, currency, age, launch, month)
                for category in categories for site, currency in SITE_CURRENCIES.items()
            )
    return pd.DataFrame(rows, columns=SALES_KEYS + ["首次上架月", "年月"])


def columns(frame, recent=True):
    labels = {"款数", *METRICS, *(f"{metric}_n" for metric in METRICS), "rows", "listed"}
    dates = {"origin", "sales_cutoff", "上架月", "首次上架月", "年月", "币种"}
    names = [name for name in frame if name not in labels | dates]
    if recent:
        return names
    return [name for name in names if not name.startswith(("lag_", "mean_", "change_", "all_category_"))
            and "_recent_" not in name]


def fit(frame, target, method):
    train = frame.dropna(subset=[target])
    if train.empty:
        return None
    names = columns(frame, recent=method != "tree_without_recent")
    categorical = [name for name in names if name in CATEGORIES]
    numerical = [name for name in names if name not in categorical]
    preprocessor = ColumnTransformer([
        ("categories", OneHotEncoder(handle_unknown="ignore", sparse_output=False), categorical),
        ("numeric", make_pipeline(SimpleImputer(strategy="median", keep_empty_features=True),
                                  StandardScaler()), numerical),
    ])
    y = train[target]
    weights = train.get(f"{target}_n")
    if y.nunique() == 1:
        estimator = DummyRegressor()
    elif method == "ridge":
        estimator = Ridge(alpha=10)
    else:
        objective = "poisson" if target != "销售额" and y.min() >= 0 else "regression"
        estimator = LGBMRegressor(
            objective=objective, n_estimators=90, learning_rate=.05, max_depth=3,
            num_leaves=7, min_child_samples=20, reg_lambda=5, n_jobs=2,
            random_state=17, verbosity=-1,
        )
    model = make_pipeline(preprocessor, estimator)
    params = {} if weights is None else {f"{model.steps[-1][0]}__sample_weight": weights}
    model.fit(train[names], y, **params)
    return model, names, target != "销售额" or y.min() >= 0


def predict(fitted, frame):
    if fitted is None or frame.empty:
        return np.full(len(frame), np.nan)
    model, names, nonnegative = fitted
    values = model.predict(frame[names])
    return values.clip(0) if nonnegative else values


def score(actual, estimate):
    pair = pd.DataFrame({"actual": actual, "estimate": estimate}).dropna()
    delta = pair["estimate"] - pair["actual"]
    volume = pair["actual"].abs().sum()
    return dict(rows=len(pair), actual=pair["actual"].sum(min_count=1),
                WAPE=delta.abs().sum() / volume if volume else np.nan,
                MAE=delta.abs().mean(), bias=delta.sum(min_count=1))
