import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd


class TreeEnsembleTests(unittest.TestCase):
    def test_convex_blend_uses_per_row_weights(self):
        from tree_ensemble import blend_predictions
        actual = blend_predictions([10, 20], [30, 0], [0.25, 0.75])
        np.testing.assert_allclose(actual, [15, 5])
        with self.assertRaises(ValueError):
            blend_predictions([1], [2], [1.1])

    def test_weight_lookup_uses_band_then_horizon_then_global(self):
        from tree_ensemble import lookup_weights
        frame = pd.DataFrame({'预测距离': [1, 1, 2, 3]})
        table = {'global': .1, 'horizons': {'1': .2, '2': .3},
                 'bands': {'1|high': .8}}
        result = lookup_weights(frame, [.9, .5, .8, .1], table)
        np.testing.assert_allclose(result, [.8, .2, .3, .1])

    def test_selector_rejects_unstable_weight_and_can_fall_back_to_zero(self):
        from tree_ensemble import select_weight_table
        rows = []
        for fold in ('a', 'b', 'c', 'd'):
            for target in (10., 30., 100.):
                rows.append({'origin': fold, 'target': target,
                             'lightgbm_prediction': target,
                             'xgboost_prediction': target + 20,
                             'gate_probability': .8,
                             '预测距离': 1})
        selected = select_weight_table(pd.DataFrame(rows), min_segment_rows=1)
        self.assertEqual(selected['global'], 0.0)

    def test_invalid_horizon_is_rejected_before_model_files_are_read(self):
        from tree_ensemble import predict_tree_ensemble
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'metadata.json').write_text(json.dumps({
                'model_type': 'lightgbm_xgboost_ensemble',
                'supported_horizons': [1, 2, 3],
            }), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, '1..3'):
                predict_tree_ensemble(pd.DataFrame({'预测距离': [4]}), folder)

    def test_xgboost_component_fits_the_shared_feature_contract(self):
        from train_tree_ensemble import fit_xgboost_component
        frame = pd.DataFrame({'数值': [0., 1., 2., 3.],
                              '类别': [0., 1., 0., 1.],
                              '目标月销量': [0., 2., 4., 7.]})
        model = fit_xgboost_component(
            frame, ['数值', '类别'],
            {'objective': 'reg:squarederror', 'max_depth': 2,
             'learning_rate': .1, 'n_estimators': 5}, 1)
        prediction = model.predict(frame[['数值', '类别']])
        self.assertEqual(prediction.shape, (4,))
        self.assertTrue(np.isfinite(prediction).all())

    def test_metadata_records_both_schemas_and_weight_table(self):
        from train_tree_ensemble import build_metadata
        metadata = build_metadata(
            ['f'], {'cat': ['a']}, {'cat': ['a']},
            {'global': .2, 'horizons': {}, 'bands': {}},
            {'strength': 1., 'power': .5}, rows=10,
            source_hash='abc', lgb_params={}, xgb_params={})
        self.assertEqual(metadata['model_type'], 'lightgbm_xgboost_ensemble')
        self.assertEqual(metadata['supported_horizons'], [1, 2, 3])
        self.assertIn('lightgbm_categories', metadata)
        self.assertIn('xgboost_categories', metadata)

    def test_prediction_entrypoint_routes_tree_ensemble(self):
        from predict_sales import predictor_for_model_type
        predictor = predictor_for_model_type('lightgbm_xgboost_ensemble')
        self.assertEqual(predictor.__name__, 'predict_tree_ensemble')


if __name__ == '__main__':
    unittest.main()
