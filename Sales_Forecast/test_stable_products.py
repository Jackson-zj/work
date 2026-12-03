import unittest
import pandas as pd

class StableProductsTests(unittest.TestCase):
    def test_filter_requires_twelve_positive_consecutive_months_and_ignores_future(self):
        from stable_products_experiment import eligibility
        monthly = pd.DataFrame({'asin': ['a']*13, '自定义sku': ['s']*13,
            '站点': ['US']*13, '年月': pd.period_range('2024-01', periods=13, freq='M').astype(str),
            '销量': [10.]*12+[0.]})
        samples = pd.DataFrame({'asin':['a','a'], '自定义sku':['s','s'],
            '站点':['US','US'], '当前年月':['2024-12','2025-01']})
        result = eligibility(samples, monthly)
        self.assertEqual(result['eligible'].tolist(), [True, False])
        self.assertEqual(result['low_variation'].tolist(), [True, False])
        self.assertFalse(eligibility(samples, monthly.drop(index=3))['eligible'].any())
        monthly.loc[3,'销量'] = float('nan')
        self.assertFalse(eligibility(samples, monthly)['eligible'].any())

if __name__ == '__main__':
    unittest.main()
