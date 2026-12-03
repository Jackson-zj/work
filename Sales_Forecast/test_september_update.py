import unittest
from unittest.mock import patch
import build_training_dataset as builder
import pandas as pd

class SeptemberUpdateTests(unittest.TestCase):
    def test_actual_blanks_and_unmatched_products_do_not_become_zero(self):
        from update_september_data import error_report
        pred=pd.DataFrame({'asin':['a','b','c'],'自定义sku':['s']*3,'站点':['US']*3,
                           '预测月销量':[10.,20.,30.]})
        actual=pd.DataFrame({'asin':['a','b','d'],'自定义sku':['s']*3,'站点':['US']*3,
                             '销量':[5.,float('nan'),100.]})
        _,matched,report=error_report(pred,actual)
        self.assertEqual(len(matched),1)
        self.assertEqual(report['overall']['wape'],1.)
        self.assertEqual(report['predicted_with_missing_actual_sales'],1)
        self.assertEqual(report['predicted_without_actual_key'],1)
        self.assertEqual(report['actual_without_prediction_key'],1)

    def test_extended_months_preserve_september_and_target_label(self):
        months = builder.MONTHS + ['2026-09']
        record = dict(asin='B000000001',sku='s',site='US',category='c',currency='USD',
                      launch=None,source_row=3,sales=[1]*33,amounts=[2]*33,inventory=[3]*33)
        with patch.object(builder,'MONTHS',months):
            product = builder.aggregate([record])[0]
            self.assertEqual(len(product['sales']),33)
            row,label = builder.make_sample(product,31,1)
            self.assertEqual(label,1)
            row,label = builder.make_sample(product,32,1)
            self.assertEqual(row[4],'2026-09')
            self.assertIsNone(label)

if __name__ == '__main__':
    unittest.main()
