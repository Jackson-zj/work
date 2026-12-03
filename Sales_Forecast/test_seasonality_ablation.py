import unittest

import pandas as pd


class SeasonalityAblationTests(unittest.TestCase):
    def test_feature_variants_remove_only_declared_seasonality_columns(self):
        from evaluate_seasonality_ablation import feature_variants
        features = ['目标月', '去年同月销量', '去年目标同月销量', '近一月销量']
        variants = feature_variants(features)
        self.assertEqual(variants['full'], features)
        self.assertNotIn('目标月', variants['without_target_month'])
        self.assertNotIn('去年同月销量', variants['without_yoy'])
        self.assertNotIn('去年目标同月销量', variants['without_yoy'])
        self.assertEqual(variants['without_all_seasonality'], ['近一月销量'])

    def test_matched_metrics_reject_missing_variant_rows(self):
        from evaluate_seasonality_ablation import matched_ablation_metrics
        frame = pd.DataFrame({
            'row_id': [1, 2, 1], 'variant': ['full', 'full', 'without_yoy'],
            'target': [10., 20., 10.], 'prediction': [9., 19., 8.],
            '预测距离': [1, 1, 1], '目标月': [6, 6, 6],
        })
        with self.assertRaisesRegex(ValueError, 'identical rows'):
            matched_ablation_metrics(frame)

    def test_matched_metrics_report_wape_change_against_full(self):
        from evaluate_seasonality_ablation import matched_ablation_metrics
        rows = []
        for variant, predictions in [('full', [9., 18.]),
                                     ('without_target_month', [8., 16.])]:
            for row_id, (target, prediction) in enumerate(zip([10., 20.], predictions)):
                rows.append({'row_id': row_id, 'variant': variant,
                             'target': target, 'prediction': prediction,
                             '预测距离': 1, '目标月': 6})
        report = matched_ablation_metrics(pd.DataFrame(rows))
        self.assertAlmostEqual(report['full']['overall']['wape'], .1)
        self.assertAlmostEqual(
            report['without_target_month']['overall']['wape_change'], .1)


if __name__ == '__main__':
    unittest.main()
