from . import train_short as train


def test_three_month_window_has_exactly_six_batch_months():
    assert hasattr(train, "short_sales_rows")
    rows = train.short_sales_rows(["A"], "2026-09")
    assert set(zip(rows["首次上架月"], rows["年月"])) == {
        ("2026-10", "2026-10"), ("2026-10", "2026-11"),
        ("2026-10", "2026-12"), ("2026-11", "2026-11"),
        ("2026-11", "2026-12"), ("2026-12", "2026-12"),
    }


def test_batch_totals_keep_missing_metrics_distinct_from_zero_launches():
    import pandas as pd

    rows = train.short_sales_rows(["A"], "2026-09")
    observed = rows[rows["首次上架月"].eq("2026-11")].assign(
        销量=5.0, 销量_n=1, 销售额=20.0, 销售额_n=2,
    )
    counts = pd.DataFrame({
        "类目": ["A"] * 3,
        "上架月": ["2026-10", "2026-11", "2026-12"],
        "款数": [0, 2, 1],
    })
    data = train.attach_labels(rows, observed, counts)
    zero = data["款数"].eq(0)
    partial = data["款数"].eq(2)
    assert data.loc[zero, ["批次销量", "批次销售额"]].eq(0).all().all()
    assert data.loc[partial, "批次销量"].isna().all()
    assert data.loc[partial, "批次销售额"].eq(40).all()
    assert data.loc[data["款数"].eq(1), "批次销售额"].isna().all()
