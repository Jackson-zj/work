import pandas as pd
import pytest

from historical_features import augment_asof


def test_asof_features_ignore_future_and_preserve_missing():
    monthly = pd.DataFrame({
        'asin': ['A'] * 15, '自定义sku': ['S'] * 15, '站点': ['US'] * 15,
        '年月': pd.period_range('2024-01', periods=15, freq='M').astype(str),
        '销量': [2, 0, 4, None, 8, 0, 0, 6, 0, 1, 0, 3, 5, 2, 999],
        '月末库存': [10] * 14 + [999],
    })
    sample = pd.DataFrame({'asin': ['A'], '自定义sku': ['S'], '站点': ['US'], '当前年月': ['2025-02']})
    result = augment_asof(sample, monthly)
    assert result.loc[0, '去年同月销量'] == 0
    assert result.loc[0, '近三月非零月数'] == 3
    assert result.loc[0, '近六月缺失月数'] == 0
    assert result.loc[0, '近一月库存为零'] == 0
    changed = monthly.copy()
    changed.loc[14, ['销量', '月末库存']] = [0, 0]
    pd.testing.assert_frame_equal(result, augment_asof(sample, changed))


def test_missing_origin_is_not_zero_and_duplicate_key_rejected():
    sample = pd.DataFrame({'asin': ['A'], '自定义sku': ['S'], '站点': ['US'], '当前年月': ['2024-03']})
    monthly = pd.DataFrame({'asin': ['A'], '自定义sku': ['S'], '站点': ['US'], '年月': ['2024-02'], '销量': [0], '月末库存': [None]})
    result = augment_asof(sample, monthly)
    assert pd.isna(result.loc[0, '近一月库存为零'])
    assert result.loc[0, '近三月缺失月数'] == 2
    with pytest.raises(ValueError, match='Duplicate'):
        augment_asof(sample, pd.concat([monthly, monthly]))


def test_optional_operating_history_uses_only_completed_months():
    sample = pd.DataFrame({'asin': ['A'], '自定义sku': ['S'], '站点': ['US'], '当前年月': ['2025-03']})
    monthly = pd.DataFrame({'asin': ['A'] * 4, '自定义sku': ['S'] * 4, '站点': ['US'] * 4,
                            '年月': ['2025-01', '2025-02', '2025-03', '2025-04'],
                            '销量': [2, 3, 4, 999], '月末库存': [1, 1, 1, 999],
                            'returns': [0, 1, 2, 999], 'ads': [10, 20, 30, 999],
                            'storage': [2, 3, 4, 999]})
    result = augment_asof(sample, monthly)
    assert result.loc[0, '近三月退货数'] == 3
    assert result.loc[0, '近三月广告费'] == 60
    assert result.loc[0, '近三月仓储费'] == 9
    changed = monthly.copy()
    changed.loc[3, ['returns', 'ads', 'storage']] = [0, 0, 0]
    pd.testing.assert_frame_equal(result, augment_asof(sample, changed))
    monthly.loc[1, 'ads'] = None
    assert pd.isna(augment_asof(sample, monthly).loc[0, '近三月广告费'])
