import json
import tempfile
import unittest
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd


class HighVelocityExpertTests(unittest.TestCase):
    def test_blend_clips_probability_and_zero_strength_reproduces_base(self):
        from high_velocity_expert import blend_predictions

        base = np.array([10.0, 20.0, 30.0])
        expert = np.array([30.0, 40.0, 50.0])

        np.testing.assert_allclose(
            blend_predictions(base, expert, [-1, .5, 2], 1.0, 1.0),
            [10.0, 30.0, 50.0])
        np.testing.assert_allclose(
            blend_predictions(base, expert, [.2, .8, 1], 0.0, 2.0), base)

    def test_selector_requires_guardrail_and_three_improved_folds(self):
        from high_velocity_expert import select_blend

        rows = []
        for origin in ['a', 'b', 'c', 'd']:
            rows.extend([
                dict(origin=origin, target=100.0, base_prediction=70.0,
                     expert_prediction=90.0, gate_probability=1.0),
                dict(origin=origin, target=10.0, base_prediction=10.0,
                     expert_prediction=40.0, gate_probability=0.0),
            ])
        selected = select_blend(pd.DataFrame(rows), strengths=[0, 1], powers=[1])

        self.assertEqual(selected['strength'], 1.0)
        self.assertEqual(selected['improved_folds'], 4)
        self.assertLess(selected['metrics']['sales_21_plus']['wape'],
                        selected['baseline_metrics']['sales_21_plus']['wape'])

    def test_invalid_horizon_is_rejected_before_model_loading(self):
        from high_velocity_expert import predict_high_velocity_expert

        with tempfile.TemporaryDirectory() as directory:
            Path(directory, 'metadata.json').write_text(json.dumps({
                'model_type': 'high_velocity_expert',
                'supported_horizons': [1, 2, 3],
            }), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, '1..3'):
                predict_high_velocity_expert(
                    pd.DataFrame({'预测距离': [4]}), directory)

    def test_saved_models_round_trip(self):
        from high_velocity_expert import blend_predictions, predict_high_velocity_expert

        frame = pd.DataFrame({
            '预测距离': [1, 2, 3, 1, 2, 3],
            '近三月平均销量': [1., 5., 20., 40., 80., 120.],
        })
        target = np.array([1., 4., 18., 45., 90., 140.])
        high = (target > 20).astype(int)
        common = dict(n_estimators=5, num_leaves=3, min_child_samples=1,
                      verbosity=-1, random_state=7, n_jobs=1)
        base = lgb.LGBMRegressor(**common).fit(frame, target)
        expert = lgb.LGBMRegressor(**common).fit(
            frame, target, sample_weight=np.where(target > 20, 2., 1.))
        gate = lgb.LGBMClassifier(**common).fit(frame, high)
        expected = blend_predictions(
            base.predict(frame), expert.predict(frame),
            gate.predict_proba(frame)[:, 1], .75, 1.0)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base.booster_.save_model(str(root / 'base_model.txt'))
            expert.booster_.save_model(str(root / 'expert_model.txt'))
            gate.booster_.save_model(str(root / 'gate_model.txt'))
            (root / 'metadata.json').write_text(json.dumps({
                'model_type': 'high_velocity_expert',
                'features': list(frame.columns), 'categories': {},
                'supported_horizons': [1, 2, 3],
                'blend': {'strength': .75, 'power': 1.0},
            }, ensure_ascii=False), encoding='utf-8')

            np.testing.assert_allclose(
                predict_high_velocity_expert(frame, root), expected)

    def test_training_weights_and_gate_labels_use_target_only_during_fit(self):
        from train_high_velocity_expert import gate_labels, target_weights

        target = pd.Series([0, 20, 21, 100, 101])
        np.testing.assert_array_equal(target_weights(target), [1, 1, 2, 2, 3])
        np.testing.assert_array_equal(gate_labels(target), [0, 0, 1, 1, 1])

    def test_strict_split_excludes_targets_at_or_after_origin(self):
        from train_high_velocity_expert import strict_split

        origin = pd.Period('2025-06', freq='M').ordinal
        frame = pd.DataFrame({
            '_target': [origin - 1, origin, origin + 1],
            '_current': [origin - 2, origin, origin],
        })
        train, valid = strict_split(frame, '2025-06')

        self.assertEqual(train.index.tolist(), [0])
        self.assertEqual(valid.index.tolist(), [1, 2])

    def test_fit_models_returns_three_models_and_balanced_gate(self):
        from train_high_velocity_expert import fit_models

        frame = pd.DataFrame({
            '近三月平均销量': np.tile([0., 5., 25., 120.], 10),
            '目标月销量': np.tile([0., 8., 30., 140.], 10),
        })
        models = fit_models(
            frame, ['近三月平均销量'],
            {'learning_rate': .1, 'num_leaves': 5, 'n_estimators': 5,
             'random_state': 7, 'n_jobs': 1, 'verbosity': -1,
             'deterministic': True, 'force_col_wise': True}, 1)

        self.assertEqual(set(models), {'base', 'expert', 'gate'})
        self.assertEqual(len(models['gate'].predict_proba(
            frame[['近三月平均销量']])), len(frame))

    def test_prediction_entrypoint_routes_high_velocity_expert(self):
        from high_velocity_expert import predict_high_velocity_expert
        from predict_sales import predictor_for_model_type

        self.assertIs(
            predictor_for_model_type('high_velocity_expert'),
            predict_high_velocity_expert)


if __name__ == '__main__':
    unittest.main()
