import numpy as np
import pandas as pd
import pytest

from calibrate_sales_predictions import apply_shape_calibration, attach_history, prefer_candidate, score_candidate, route_weighted_prediction


def test_shape_calibration_uses_only_prediction_and_origin_history():
    frame = pd.DataFrame({
        'prediction': [4.0, 12.0, 90.0, 90.0],
        '近三月平均销量': [2.0, 10.0, 70.0, 5.0],
        '连续零销量月数': [0, 2, 0, 0],
        '目标月销量': [300.0, 0.0, 0.0, 300.0],
    })
    adjusted = apply_shape_calibration(frame, low_scale=.75, zero_scale=.5,
                                       high_scale=1.2, high_threshold=60)
    np.testing.assert_allclose(adjusted, [3, 4.5, 108, 90])
    changed = frame.copy()
    changed['目标月销量'] = [0.0, 300.0, 300.0, 0.0]
    np.testing.assert_allclose(adjusted, apply_shape_calibration(
        changed, low_scale=.75, zero_scale=.5, high_scale=1.2,
        high_threshold=60))


def test_attach_history_rejects_duplicate_product_origin_horizon():
    predictions = pd.DataFrame({'asin': ['A'], '自定义sku': ['S'], '站点': ['US'],
                                '当前年月': ['2026-01'], '预测距离': [1],
                                'prediction': [10.0]})
    history = pd.DataFrame({'asin': ['A', 'A'], '自定义sku': ['S', 'S'],
                            '站点': ['US', 'US'], '当前年月': ['2026-01', '2026-01'],
                            '预测距离': [1, 1], '近三月平均销量': [5.0, 5.0],
                            '连续零销量月数': [0, 0]})
    with pytest.raises(ValueError):
        attach_history(predictions, history)


def test_equal_scores_keep_the_first_configuration():
    earlier = (0.2, 'unweighted', {'low_scale': 1.0})
    later = (0.2, 'unweighted', {'low_scale': .7})
    assert prefer_candidate(later, earlier) is False


def test_low_threshold_spares_moderate_first_predictions():
    frame = pd.DataFrame({'prediction': [8.0, 15.0],
                          '近三月平均销量': [5.0, 5.0],
                          '连续零销量月数': [0, 0]})
    adjusted = apply_shape_calibration(frame, low_scale=.7, zero_scale=1.0,
                                       high_scale=1.0, high_threshold=60,
                                       low_threshold=10)
    np.testing.assert_allclose(adjusted, [5.6, 15.0])


def test_score_rejects_harm_to_21_to_100_band():
    baseline = {'total_wape': .5, 'low_error': 100, 'high_wape': .5,
                'mid_wape': .2, 'top_wape': .7}
    actual = np.array([0, 50, 200])
    prediction = np.array([0, 25, 200])
    assert score_candidate(actual, prediction, baseline) is None


def test_weighted_prediction_only_routes_high_potential_items():
    frame = pd.DataFrame({'base_prediction': [5.0, 50.0, 100.0],
                          'weighted_prediction': [8.0, 60.0, 120.0],
                          '近三月平均销量': [2.0, 40.0, 5.0]})
    np.testing.assert_allclose(route_weighted_prediction(frame, 40, 20), [5, 60, 100])


def test_business_priority_allows_low_sales_error_to_rise_within_total_guardrail():
    actual = np.array([0, 50, 200])
    prediction = np.array([5, 45, 170])
    baseline = {'total_wape': .20, 'low_error': 0,
                'high_wape': .20, 'mid_wape': .20, 'top_wape': .20}
    assert score_candidate(actual, prediction, baseline) is not None
