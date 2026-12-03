import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from sales_model import predict_two_stage
from train_two_stage_sales import (combine_predictions, positive_training_rows,
                                   fit_pair, compare_with_baseline, diagnostic_metrics)


class TwoStageSalesTests(unittest.TestCase):
    def test_combination_is_probability_times_conditional_sales(self):
        result = combine_predictions([0, .25, 1], [40, 20, -3])
        np.testing.assert_array_equal(result, [0, 5, 0])

    def test_positive_training_rows_excludes_zero_only_from_training(self):
        frame = pd.DataFrame({'目标月销量': [0, 7, 0, 2]}, index=[8, 7, 6, 5])
        self.assertEqual(positive_training_rows(frame).index.tolist(), [7, 5])
        self.assertEqual(frame.index.tolist(), [8, 7, 6, 5])

    def test_predict_two_stage_rejects_unsupported_horizon_before_loading_models(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, 'metadata.json').write_text(
                '{"model_type":"two_stage","supported_horizons":[1,2,3]}',
                encoding='utf-8')
            with self.assertRaisesRegex(ValueError, '1..3'):
                predict_two_stage(pd.DataFrame({'预测距离': [4]}), directory)

    def test_fit_pair_trains_regressor_only_on_positive_labels(self):
        frame = pd.DataFrame({'近一月销量': np.tile([0, 1, 3, 8, 20, 40], 20),
                              '目标月销量': np.tile([0, 0, 1, 5, 15, 35], 20)})
        classifier, regressor, counts = fit_pair(
            frame, ['近一月销量'], {'learning_rate': .1, 'num_leaves': 7},
            {'learning_rate': .05, 'num_leaves': 9}, 10, 20, 1)
        self.assertEqual(counts, {'rows': 120, 'positive_rows': 80})
        self.assertEqual(classifier.get_params()['n_estimators'], 10)
        self.assertEqual(regressor.get_params()['n_estimators'], 20)
        self.assertEqual(len(classifier.predict_proba(frame[['近一月销量']])), 120)
        self.assertEqual(len(regressor.predict(frame[['近一月销量']])), 120)

    def test_comparison_rejects_extra_baseline_rows(self):
        new = pd.DataFrame({'key': [1], '目标月销量': [2], '预测月销量': [3]})
        old = pd.DataFrame({'key': [1, 2], '目标月销量': [2, 4], '预测月销量': [3, 5]})
        with self.assertRaisesRegex(ValueError, 'same rows'):
            compare_with_baseline(new, old, ['key', '目标月销量'])

    def test_diagnostics_handles_all_positive_comparison(self):
        frame = pd.DataFrame({'目标月销量': [2, 4], '有销量概率': [.8, .9],
                              '有销量时预测销量': [3, 5], '预测月销量': [2.4, 4.5],
                              '近一月销量': [1, 8]})
        result = diagnostic_metrics(frame)
        self.assertIsNone(result['zero_actual_mean_prediction'])
        self.assertAlmostEqual(result['conditional_positive_mae'], 1)


if __name__ == '__main__':
    unittest.main()
