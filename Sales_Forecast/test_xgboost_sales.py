import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd


class XGBoostSalesTests(unittest.TestCase):
    def frame(self):
        return pd.DataFrame({
            '类目': ['派对', '玩具', None],
            '站点': ['US', 'DE', 'US'],
            '目标月': [2, 3, 4],
            '预测距离': [1, 2, 3],
            '当前价格': [10.0, np.nan, 30.0],
        })

    def test_encode_uses_training_categories_and_marks_unknown_as_missing(self):
        from xgboost_sales_model import encode_xgboost

        train = self.frame().iloc[:2]
        encoded, schema = encode_xgboost(train, list(train.columns))
        future = pd.DataFrame({
            '类目': ['未知'], '站点': ['US'], '目标月': [5],
            '预测距离': [1], '当前价格': [20.0],
        })
        future_encoded, _ = encode_xgboost(future, list(train.columns), schema)

        self.assertEqual(encoded.dtypes.tolist(), [np.dtype('float32')] * 5)
        self.assertTrue(np.isnan(future_encoded.loc[0, '类目']))
        self.assertEqual(future_encoded.loc[0, '站点'], schema['站点'].index('US'))

    def test_saved_booster_round_trip_and_horizon_validation(self):
        import xgboost as xgb
        from xgboost_sales_model import encode_xgboost, predict_xgboost

        frame = self.frame()
        features = list(frame.columns)
        encoded, schema = encode_xgboost(frame, features)
        model = xgb.XGBRegressor(n_estimators=3, max_depth=2, n_jobs=1,
                                 random_state=7, objective='reg:squarederror')
        model.fit(encoded, [1.0, 2.0, 3.0])
        expected = np.maximum(0, model.predict(encoded))

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            model.save_model(root / 'model.json')
            (root / 'metadata.json').write_text(json.dumps({
                'model_type': 'xgboost_unified_horizon',
                'features': features,
                'categories': schema,
                'supported_horizons': [1, 2, 3],
            }, ensure_ascii=False), encoding='utf-8')

            np.testing.assert_allclose(predict_xgboost(frame, root), expected)
            invalid = frame.copy()
            invalid.loc[0, '预测距离'] = 4
            with self.assertRaisesRegex(ValueError, '1..3'):
                predict_xgboost(invalid, root)

    def test_prediction_entrypoint_routes_xgboost_metadata(self):
        from predict_sales import predictor_for_model_type
        from xgboost_sales_model import predict_xgboost

        self.assertIs(
            predictor_for_model_type('xgboost_unified_horizon'),
            predict_xgboost,
        )

    def test_lightgbm_entrypoint_does_not_eagerly_import_xgboost(self):
        completed = subprocess.run(
            [sys.executable, '-c',
             "import predict_sales,sys; assert 'xgboost' not in sys.modules"],
            capture_output=True, text=True, check=False)
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_fit_helper_trains_with_and_without_validation(self):
        from train_xgboost_sales_model import fit_xgboost

        x = pd.DataFrame({'feature': np.arange(12, dtype='float32')})
        y = pd.Series(np.arange(12, dtype='float32'))
        params = {'objective': 'reg:squarederror', 'max_depth': 2,
                  'learning_rate': 0.1}

        fixed = fit_xgboost(params, x, y, rounds=4, threads=1)
        stopped = fit_xgboost(params, x.iloc[:8], y.iloc[:8], rounds=20,
                              threads=1, valid=(x.iloc[8:], y.iloc[8:]))

        self.assertEqual(fixed.n_estimators, 4)
        self.assertTrue(hasattr(stopped, 'best_iteration'))


if __name__ == '__main__':
    unittest.main()
