import unittest
import numpy as np
import pandas as pd


class RunProtocolTests(unittest.TestCase):
    def test_horizon_fold_counts_and_label_availability(self):
        from forecast.run import evaluation_origins
        for h,n in [(1,6),(2,5),(3,4)]:
            origins=evaluation_origins(h,'test')
            self.assertEqual(len(origins),n)
            self.assertTrue(all(o+pd.DateOffset(months=h)<=pd.Timestamp('2026-10-01') for o in origins))
        last_validation=max(o+pd.DateOffset(months=h) for h in [1,2,3] for o in evaluation_origins(h,'validation'))
        self.assertLess(last_validation,min(evaluation_origins(3,'test')))

    def test_selection_depends_only_on_validation(self):
        from forecast.run import select_methods
        metrics=pd.DataFrame({'horizon':[1,1,1,1],
            'method':['core_split','core_flow','core_direct','baseline_split'],
            'wape':[.2,.15,.25,.3]})
        chosen=select_methods(metrics)
        self.assertEqual(chosen['1']['split_pure'],'core_split')
        self.assertEqual(chosen['1']['split_selected'],'core_flow')
        self.assertEqual(chosen['1']['direct_selected'],'core_direct')

    def test_rule_components_match_fallback_sales(self):
        from forecast.data import clean_source
        from forecast.features import build_origin_features,make_samples
        raw=pd.DataFrame({'日期':['2025-01-01~2025-01-31'],'ASIN':['A'],
            '店铺/站点':['a:US'],'MSKU':['M'],'销量':[31.],
            'Sessions-Total':['-'],'订单量':[31]})
        d,_=clean_source(raw);f,_=build_origin_features(d);s=make_samples(f,d,1)
        self.assertAlmostEqual(s.iloc[0].base_sessions*s.iloc[0].base_cvr,s.iloc[0].baseline_split)
        self.assertAlmostEqual(s.iloc[0].baseline_split,28.)


if __name__=='__main__':unittest.main()
