import unittest
import json
import tempfile
from pathlib import Path
import pandas as pd
import numpy as np
from sales_model import (prepare, encode, metrics, split_at, horizon_group,
                         route_horizons, validate_supported_horizons)


class SalesModelTests(unittest.TestCase):
    def frame(self):
        return pd.DataFrame({'asin':['a']*3, '自定义sku':['s']*3,
            '当前年月':['2024-12','2025-01','2025-02'], '预测距离':[2,1,1],
            '目标月':[2,2,3], '类目':['a','b','c'], '目标月销量':[3,4,5]})

    def test_cross_year_and_purge(self):
        d, features = prepare(self.frame())
        self.assertEqual(str(pd.Period(ordinal=int(d['_target'].iloc[0]),freq='M')), '2025-02')
        tr, va = split_at(d, '2025-01')
        self.assertEqual(len(tr), 0)
        self.assertEqual(va.index.tolist(), [1])
        tr, va = split_at(d, '2025-02')
        self.assertEqual(tr.index.tolist(), [0,1])
        self.assertFalse(set(features) & {'asin','自定义sku','当前年月','目标月销量','_target','_current'})

    def test_unknown_category_and_order(self):
        d, features = prepare(self.frame())
        x, schema = encode(d.iloc[:1], features)
        y, _ = encode(d.iloc[1:], features, schema)
        self.assertTrue(y['类目'].isna().all())
        self.assertEqual(list(x), features)

    def test_metrics_zero_and_clipping(self):
        self.assertIsNone(metrics([0,0],[0,1])['wape'])
        self.assertAlmostEqual(metrics([0,2],[-5,3])['mae'], .5)

    def test_invalid_target_rejected(self):
        d=self.frame(); d.loc[0,'目标月销量']=-1
        with self.assertRaises(ValueError): prepare(d)

    def test_tuning_targets_do_not_overlap_test(self):
        from train_sales_model import CUTOFFS, TEST_CUTOFF
        for cutoff in CUTOFFS:
            self.assertLessEqual(pd.Period(cutoff, freq='M')+6,
                                 pd.Period(TEST_CUTOFF, freq='M'))

    def test_horizon_group_routes_supported_distances(self):
        self.assertEqual([horizon_group(v) for v in [1,2,3]],
                         ['horizon_1_2','horizon_1_2','horizon_3'])

    def test_horizon_group_rejects_values_outside_integer_one_to_three(self):
        for value in [0, 4, 5, 6, 7, 1.5, np.nan, '1']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                horizon_group(value)

    def test_route_horizons_preserves_original_positions(self):
        frame=pd.DataFrame({'预测距离':[3,1,2]},index=[9,7,5])
        routed=route_horizons(frame)
        self.assertEqual(routed, {'horizon_1_2':[1,2],
                                  'horizon_3':[0]})

    def test_versioned_run_does_not_invalidate_published_model(self):
        from train_sales_model_by_horizon import begin_versioned_run
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            (root/'metadata.json').write_text('{"published":true}',encoding='utf-8')
            (root/'verification.json').write_text('{"valid":true}',encoding='utf-8')
            version,path=begin_versioned_run(root,'20260921-150000')
            self.assertEqual(version,'20260921-150000')
            self.assertEqual(path,root/'versions'/'20260921-150000')
            self.assertEqual(json.loads((root/'metadata.json').read_text()),{'published':True})
            self.assertEqual(json.loads((root/'verification.json').read_text()),{'valid':True})
            status=json.loads((root/'run_status.json').read_text(encoding='utf-8'))
            self.assertEqual(status['status'],'in_progress')
            self.assertEqual(status['version'],version)

    def test_metric_change_handles_undefined_and_zero_baseline(self):
        from train_sales_model_by_horizon import metric_change
        absolute,relative=metric_change(.5,.4)
        self.assertAlmostEqual(absolute,.1)
        self.assertAlmostEqual(relative,.25)
        self.assertEqual(metric_change(None,.4),(None,None))
        self.assertEqual(metric_change(.5,None),(None,None))
        self.assertEqual(metric_change(.5,0),(None,None))

    def test_filter_training_horizons_keeps_only_one_to_three(self):
        from train_sales_model import filter_training_horizons
        frame=pd.DataFrame({'预测距离':[1,2,3,4,5,6]})
        filtered=filter_training_horizons(frame,3)
        self.assertEqual(filtered['预测距离'].tolist(),[1,2,3])

    def test_unified_model_rejects_prediction_distance_four(self):
        frame=pd.DataFrame({'预测距离':[1,3,4]})
        with self.assertRaisesRegex(ValueError,'1..3'):
            validate_supported_horizons(frame,[1,2,3])


if __name__ == '__main__': unittest.main()
