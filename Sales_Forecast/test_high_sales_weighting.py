import numpy as np
import pandas as pd

from evaluate_high_sales_weighting import apply_prediction_calibration, business_metrics, sales_weights, select_candidate


def test_sales_weights_only_upweight_training_labels_above_20():
    labels = pd.Series([0, 5, 20, 21, 100, 101, 500])
    assert sales_weights(labels, (1, 2, 4)).tolist() == [1, 1, 1, 2, 2, 4, 4]


def test_prediction_calibration_routes_on_prediction_not_actual():
    prediction = np.array([5.0, 20.0, 21.0, 100.0])
    actual = np.array([500.0, 500.0, 0.0, 0.0])
    first = apply_prediction_calibration(prediction, threshold=20, scale=1.2)
    second = apply_prediction_calibration(prediction, threshold=20, scale=1.2, actual=actual)
    assert first.tolist() == [5.0, 20.0, 25.2, 120.0]
    assert second.tolist() == first.tolist()


def test_business_metrics_reports_positive_high_sales_separately():
    result = business_metrics(pd.Series([0, 10, 50, 200]), np.array([5, 8, 40, 150]))
    assert result['overall']['wape'] == 67 / 260
    assert result['positive_only']['wape'] == 62 / 260
    assert result['sales_21_plus']['wape'] == 60 / 250
    assert result['sales_101_plus']['bias'] == -0.25


def test_selection_uses_raw_unweighted_wape_as_guardrail():
    options = {
        'unweighted_raw': {'score': .40, 'metrics': {'overall': {'wape': .44}}},
        'unweighted_calibrated': {'score': .35, 'metrics': {'overall': {'wape': .455}}},
        'weighted_raw': {'score': .37, 'metrics': {'overall': {'wape': .448}}},
    }
    assert select_candidate(options, max_total_wape_degradation=.01) == 'weighted_raw'
