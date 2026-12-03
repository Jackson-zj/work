import pandas as pd
import pytest

from evaluate_feature_candidates import matched_segment_metrics, official_tweedie_params, strict_split


def test_strict_split_excludes_labels_on_validation_origin():
    frame = pd.DataFrame({'当前年月': ['2025-03', '2025-04', '2025-05'],
                          '预测距离': [1, 1, 1], '目标月': [4, 5, 6], '目标月销量': [1, 2, 3]})
    train, valid = strict_split(frame, '2025-05')
    assert train['当前年月'].tolist() == ['2025-03']
    assert valid['当前年月'].tolist() == ['2025-05']


def test_segment_metrics_require_matched_rows():
    frame = pd.DataFrame({'预测距离': [1, 3], '目标月销量': [10, 0],
                          'baseline': [8, 2], 'candidate': [9, 1]})
    report = matched_segment_metrics(frame)
    assert report['overall']['baseline']['wape'] == pytest.approx(.4)
    assert report['overall']['candidate']['wape'] == pytest.approx(.2)
    assert report['horizon_1']['candidate']['wape'] == pytest.approx(.1)
    assert report['horizon_3']['candidate']['wape'] is None


def test_official_tweedie_params_preserve_saved_training_contract():
    saved = {'parameters': {'objective': 'tweedie', 'tweedie_variance_power': 1.42,
                            'num_leaves': 84}, 'n_estimators': 414}
    params = official_tweedie_params(saved)
    assert params['objective'] == 'tweedie'
    assert params['tweedie_variance_power'] == 1.42
    assert params['num_leaves'] == 84
    assert params['n_estimators'] == 414
    assert params['random_state'] == 20260917
