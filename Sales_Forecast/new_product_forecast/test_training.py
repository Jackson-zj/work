import pandas as pd

from .training import add_sales_features, count_rows, score


def test_count_features_stop_at_origin():
    months = pd.period_range("2024-01", "2025-02", freq="M").astype(str)
    history = pd.DataFrame({"类目": "A", "上架月": months, "款数": range(14)})
    row = count_rows(history, "2025-01", ["2025-02"]).iloc[0]
    assert row["lag_1"] == 12
    assert row["mean_3"] == 11
    assert row["same_month"] == 1
    assert row["款数"] == 13


def test_zero_volume_reports_absolute_error():
    metrics = score(pd.Series([0.0]), pd.Series([2.0]))
    assert metrics["MAE"] == 2
    assert pd.isna(metrics["WAPE"])


def test_sales_features_use_sales_cutoff_not_launch_cutoff():
    rows = pd.DataFrame({
        "类目": ["A", "A"], "站点": ["US", "US"], "币种": ["USD", "USD"],
        "月龄": [0, 0], "首次上架月": ["2025-01", "2025-02"],
        "年月": ["2025-01", "2025-02"], "rows": [2, 2], "listed": [1, 2],
        "销量": [3, 999], "销量_n": [2, 2], "销售额": [20, 9999], "销售额_n": [2, 2],
    })
    features = add_sales_features(rows.iloc[[1]], rows, "2025-02", "2025-01").iloc[0]
    assert features["销量_mean_historical"] == 3
    assert features["销售额_mean_recent_3"] == 20
    assert features["listed_historical"] == 0.5
