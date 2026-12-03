import datetime as dt
import unittest

import build_training_dataset as m


class TrainingDatasetTests(unittest.TestCase):
    def test_missing_sales_preserve_known_values_and_all_missing(self):
        self.assertEqual(m.sum_sales([100, None]), 100)
        self.assertEqual(m.sum_sales([0, None]), 0)
        self.assertIsNone(m.sum_sales([None, None]))

    def test_country_takes_precedence_and_currency_is_fallback(self):
        self.assertEqual(m.resolve_site('店铺：de ', 'USD'), ('DE', 'country'))
        self.assertEqual(m.resolve_site('店铺:UK', 'EUR'), ('UK', 'country'))
        self.assertEqual(m.resolve_site('店铺:FR', 'EUR'), ('DE', 'country'))
        for currency, site in [('EUR', 'DE'), ('GBP', 'UK'), ('USD', 'US')]:
            self.assertEqual(m.resolve_site('旧店铺', currency), (site, 'currency'))
        self.assertEqual(m.resolve_site(None, 'USD'), ('US', 'currency'))
        self.assertEqual(m.resolve_site('店铺:', 'MXN'), (None, 'unresolved'))
        self.assertEqual(m.resolve_site('店铺:???', 'EUR'), ('DE', 'currency'))

    def product(self, **changes):
        p = dict(asin='B012345678', sku='SKU1', category='玩具', site='DE',
                 currency='EUR', launch=dt.date(2023, 12, 1),
                 sales=list(range(1, 33)), amounts=[x * 10 for x in range(1, 33)],
                 inventory=[1000 + x for x in range(32)])
        p.update(changes)
        return p

    def test_current_month_and_lags_do_not_shift_into_future(self):
        row, label = m.make_sample(self.product(), 5, 1)
        self.assertEqual(row[:8], ['B012345678', 'SKU1', '玩具', 'DE', '2024-06', 7, 1, 6])
        self.assertEqual(row[8:14], [6, 5, 4, 3, 2, 1])
        self.assertEqual(row[14:18], [5, 3.5, 'EUR', 10])
        self.assertEqual(label, 7)

    def test_cross_year_and_unknown_targets(self):
        row, label = m.make_sample(self.product(), 11, 2)
        self.assertEqual(row[4:7], ['2024-12', 2, 2])
        self.assertEqual(label, 14)
        self.assertIsNone(m.make_sample(self.product(), 31, 1)[1])

    def test_short_or_missing_history_not_zero_filled(self):
        row, _ = m.make_sample(self.product(launch=None), 0, 1)
        self.assertIsNone(row[7])
        self.assertEqual(row[8:14], [1, None, None, None, None, None])
        self.assertIsNone(row[14])
        self.assertIsNone(row[15])
        sales = list(range(1, 33))
        sales[4] = None
        row, label = m.make_sample(self.product(sales=sales), 5, 1)
        self.assertIsNone(row[14])
        self.assertIsNone(row[15])
        self.assertEqual(label, 7)
        self.assertIsNone(m.make_sample(self.product(sales=sales), 3, 1)[1])

    def test_before_launch_is_not_a_sample(self):
        self.assertIsNone(m.make_sample(self.product(launch=dt.date(2024, 7, 31)), 5, 1))
        self.assertEqual(m.make_sample(self.product(launch=dt.date(2024, 6, 30)), 5, 1)[0][7], 0)

    def test_grouping_merges_shops_but_not_asin_or_sku_or_site(self):
        a = dict(self.product(), source_row=3, shop='A:DE')
        b = dict(self.product(), source_row=4, shop='B:FR', category='其他',
                 sales=[None] * 32, amounts=[None] * 32, launch=None)
        c = dict(self.product(), source_row=5, shop='C:DE', sales=[2] * 32,
                 amounts=[40] * 32, launch=dt.date(2024, 1, 1))
        groups = m.aggregate([a, b, c, dict(a, site='UK'), dict(a, sku='SKU2')])
        self.assertEqual(len(groups), 3)
        p = next(p for p in groups if p['site'] == 'DE' and p['sku'] == 'SKU1')
        self.assertEqual(p['sales'][0], 3)
        self.assertEqual(p['category'], '玩具')
        self.assertEqual(p['launch'], dt.date(2023, 12, 1))
        self.assertEqual(p['source_rows'], [3, 4, 5])
        # Missing revenue in any member must not produce a fabricated group price.
        self.assertIsNone(m.make_sample(p, 0, 1)[0][17])
        p = m.aggregate([a, c])[0]
        self.assertAlmostEqual(m.make_sample(p, 0, 1)[0][17], 50 / 3)

    def test_currency_conflict_keeps_sales_and_blanks_price(self):
        a = dict(self.product(), source_row=3, shop='A:DE')
        b = dict(a, currency='USD', source_row=4)
        p = m.aggregate([a, b])[0]
        self.assertEqual(p['sales'][0], 2)
        self.assertIsNone(p['currency'])
        self.assertIsNone(m.make_sample(p, 0, 1)[0][17])

    def test_inventory_is_current_month_end_for_all_six_horizons(self):
        for horizon in range(1, 7):
            row, _ = m.make_sample(self.product(), 11, horizon)
            self.assertEqual(len(row), 19)
            self.assertEqual(row[18], 1011)
        row, label = m.make_sample(self.product(inventory=[None] * 32), 5, 1)
        self.assertIsNone(row[18])
        self.assertEqual(label, 7)

    def test_inventory_merges_partial_missing_but_preserves_all_missing(self):
        a = dict(self.product(inventory=[100, 0, None] + [5] * 29), source_row=3)
        b = dict(self.product(inventory=[None] * 32), source_row=4)
        p = m.aggregate([a, b])[0]
        self.assertEqual(p['inventory'][:3], [100, 0, None])
        self.assertEqual(p['missing_inventory'][:3], [1, 1, 2])

    def test_inventory_headers_handle_both_workbook_formats(self):
        top, bottom = [], []
        for metric in ('销售数量', '订单销售额（本位币）', '库存'):
            for year, count in ((2024, 12), (2025, 12), (2026, 8)):
                for month in range(1, count + 1):
                    top.append((f'{year}库存' if metric == '库存' and year < 2026 else f'{year}年{metric}') if month == 1 else None)
                    bottom.append((f'库存（{year % 100}.{month}月）' if year < 2026 else f'26.{month}月') if metric == '库存' else f'{month}月')
        columns = m.column_map(top, bottom)
        self.assertEqual(columns['inventory']['2024-01'], 64)
        self.assertEqual(columns['inventory']['2025-12'], 87)
        self.assertEqual(columns['inventory']['2026-08'], 95)

    def test_parse_launch_date_does_not_use_development_date(self):
        self.assertEqual(m.parse_launch('2024/6/15'), dt.date(2024, 6, 15))
        self.assertEqual(m.parse_launch(dt.datetime(2024, 6, 15)), dt.date(2024, 6, 15))
        self.assertIsNone(m.parse_launch(None))
        self.assertIsNone(m.parse_launch('未知'))


if __name__ == '__main__':
    unittest.main()
