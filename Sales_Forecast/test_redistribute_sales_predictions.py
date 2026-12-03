import numpy as np
import pandas as pd

from redistribute_sales_predictions import redistribute


def test_redistribution_lowers_low_and_raises_high_without_changing_group_total():
    frame = pd.DataFrame({
        'origin': ['2026-02'] * 4,
        '站点': ['US', 'US', 'US', 'DE'],
        '预测距离': [1, 1, 1, 1],
        'prediction': [10.0, 100.0, 30.0, 10.0],
        '近三月平均销量': [5.0, 80.0, 25.0, 5.0],
        '连续零销量月数': [1, 0, 0, 1],
        '目标月销量': [200.0, 0.0, 0.0, 0.0],
    })
    result = redistribute(frame, donor_threshold=20, receiver_threshold=60,
                          history_threshold=20, fraction=.3)
    np.testing.assert_allclose(result, [7, 103, 30, 10])
    changed = frame.copy()
    changed['目标月销量'] = [0, 200, 200, 200]
    np.testing.assert_allclose(result, redistribute(changed, 20, 60, 20, .3))
