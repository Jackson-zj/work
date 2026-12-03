"""As-of monthly features for SKU-site demand forecasting."""

import numpy as np
import pandas as pd

KEY = ['asin', '自定义sku', '站点']
FEATURES = ['近三月非零月数', '近六月非零月数', '近三月缺失月数', '近六月缺失月数',
            '连续零销量月数', '近六月销量标准差', '近三月对前三月销量比', '去年同月销量',
            '去年目标同月销量', '近一月库存为零']
EXTRA_FEATURES = {'returns': '近三月退货数', 'ads': '近三月广告费', 'storage': '近三月仓储费'}


def augment_asof(samples: pd.DataFrame, monthly: pd.DataFrame) -> pd.DataFrame:
    """Add features using only monthly records at or before each origin."""
    required_sample = set(KEY + ['当前年月'])
    required_monthly = set(KEY + ['年月', '销量', '月末库存'])
    if not required_sample.issubset(samples) or not required_monthly.issubset(monthly):
        raise ValueError('Missing sample or monthly columns')
    if monthly.duplicated(KEY + ['年月']).any():
        raise ValueError('Duplicate monthly product key')
    lookup = {}
    for row in monthly[KEY + ['年月', '销量', '月末库存']].itertuples(index=False, name=None):
        lookup[tuple(str(v) for v in row[:3]) + (pd.Period(row[3], freq='M').ordinal,)] = row[4:]
    values = []
    for row in samples[KEY + ['当前年月']].itertuples(index=False, name=None):
        key = tuple(str(v) for v in row[:3])
        origin = pd.Period(row[3], freq='M').ordinal
        sales = [lookup.get(key + (origin - j,), (None, None))[0] for j in range(13)]
        recent3, recent6 = sales[:3], sales[:6]
        nonzero3 = sum(v is not None and pd.notna(v) and v > 0 for v in recent3)
        nonzero6 = sum(v is not None and pd.notna(v) and v > 0 for v in recent6)
        missing3 = sum(v is None or pd.isna(v) for v in recent3)
        missing6 = sum(v is None or pd.isna(v) for v in recent6)
        streak = 0
        for v in sales:
            if v is None or pd.isna(v) or v != 0:
                break
            streak += 1
        first = sum(recent3) if missing3 == 0 else np.nan
        previous = sales[3:6]
        second = sum(previous) if all(v is not None and pd.notna(v) for v in previous) else np.nan
        trend = first / (second + 1) if np.isfinite(first) and np.isfinite(second) else np.nan
        stock = lookup.get(key + (origin,), (None, None))[1]
        values.append([nonzero3, nonzero6, missing3, missing6, streak,
                       float(np.std(recent6)) if missing6 == 0 else np.nan,
                       trend, sales[12], np.nan,
                       float(stock == 0) if stock is not None and pd.notna(stock) else np.nan])
    result = samples.copy()
    for i, name in enumerate(FEATURES):
        result[name] = [v[i] for v in values]
    available = [kind for kind in EXTRA_FEATURES if kind in monthly]
    if available:
        extra_lookup = {}
        for row in monthly[KEY + ['年月'] + available].itertuples(index=False, name=None):
            extra_lookup[tuple(str(v) for v in row[:3]) + (pd.Period(row[3], freq='M').ordinal,)] = row[4:]
        for metric_index, kind in enumerate(available):
            sums = []
            for row in samples[KEY + ['当前年月']].itertuples(index=False, name=None):
                key = tuple(str(v) for v in row[:3])
                origin = pd.Period(row[3], freq='M').ordinal
                history = [extra_lookup.get(key + (origin - j,), (None,) * len(available))[metric_index]
                           for j in range(3)]
                sums.append(sum(history) if all(v is not None and pd.notna(v) for v in history) else np.nan)
            result[EXTRA_FEATURES[kind]] = sums
    if '预测距离' in samples:
        seasonal = []
        for row in samples[KEY + ['当前年月', '预测距离']].itertuples(index=False, name=None):
            key = tuple(str(v) for v in row[:3])
            origin = pd.Period(row[3], freq='M').ordinal
            target_prior = origin + int(row[4]) - 12
            seasonal.append(lookup.get(key + (target_prior,), (None, None))[0] if target_prior <= origin else np.nan)
        result['去年目标同月销量'] = seasonal
    return result
