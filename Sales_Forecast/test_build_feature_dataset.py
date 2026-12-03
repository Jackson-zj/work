import pandas as pd

from build_feature_dataset import build_dataset


def test_build_dataset_keeps_horizons_one_to_three_and_adds_audited_features():
    training = pd.DataFrame({'asin': ['A', 'A'], '自定义sku': ['S', 'S'], '站点': ['US', 'US'],
                             '当前年月': ['2025-03', '2025-03'], '预测距离': [1, 4]})
    monthly = pd.DataFrame({'asin': ['A'] * 3, '自定义sku': ['S'] * 3, '站点': ['US'] * 3,
                            '年月': ['2025-01', '2025-02', '2025-03'],
                            '销量': [1, 2, 3], '月末库存': [1, 1, 1]})
    extra = monthly[['asin', '自定义sku', '站点', '年月']].copy()
    extra['returns'] = [0, 1, 2]
    extra['ads'] = [10, 20, 30]
    extra['storage'] = [2, 3, 4]
    result = build_dataset(training, monthly, extra)
    assert result['预测距离'].tolist() == [1]
    assert result['近三月广告费'].tolist() == [60]
