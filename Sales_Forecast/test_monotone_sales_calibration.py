import numpy as np
import pandas as pd

from monotone_sales_calibration import apply_calibrators, fit_calibrators


def test_isotonic_curve_lowers_low_and_raises_high_without_actual_at_inference():
    training = pd.DataFrame({'预测距离': [1, 1, 1, 1],
                             'prediction': [1.0, 2.0, 100.0, 200.0],
                             '目标月销量': [0.0, 0.0, 150.0, 250.0]})
    calibrators = fit_calibrators(training)
    future = pd.DataFrame({'预测距离': [1, 1], 'prediction': [1.5, 150.0]})
    result = apply_calibrators(future, calibrators, shrink=.5)
    assert result[0] < 1.5
    assert result[1] > 150
    np.testing.assert_allclose(result, apply_calibrators(future.assign(目标月销量=[999, 0]),
                                                       calibrators, shrink=.5))
