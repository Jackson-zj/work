import unittest
import numpy as np
import pandas as pd


def raw_fixture():
    rows=[]
    for month,sessions,units in [('2025-01-01',100,10),('2025-03-01',300,30),('2025-04-01',0,0),('2025-05-01',500,50)]:
        t=pd.Timestamp(month)
        rows.append({'日期':f'{t:%Y-%m-%d}~{t+pd.offsets.MonthEnd():%Y-%m-%d}',
            '店铺/站点':'shop:US','ASIN':'A','MSKU':'M','SKU':'S','销量':units,
            '订单量':units,'Sessions-Total':sessions,'CVR':units/sessions if sessions else '-',
            '平均销售价格':10,'品类':'party','广告点击量':20,'广告曝光量':1000,'广告花费':-5})
    return pd.DataFrame(rows)


class DataFeatureTests(unittest.TestCase):
    def test_invalid_key_isolated_and_missing_not_zero(self):
        from forecast.data import clean_source
        raw=raw_fixture()
        invalid=raw.iloc[[0]].copy();invalid['ASIN']='-'
        raw=pd.concat([raw,invalid],ignore_index=True)
        raw['Sessions-Total']=raw['Sessions-Total'].astype(object)
        raw.loc[0,'Sessions-Total']='-'
        clean,quality=clean_source(raw)
        self.assertEqual(len(clean),4)
        self.assertTrue(np.isnan(clean.iloc[0].sessions))
        self.assertEqual(clean.loc[clean.month.eq(pd.Timestamp('2025-04-01')),'sessions'].iloc[0],0)
        self.assertEqual(quality['invalid_key_rows'],1)

    def test_duplicate_valid_month_rejected(self):
        from forecast.data import clean_source
        raw=raw_fixture()
        with self.assertRaisesRegex(ValueError,'duplicate'):
            clean_source(pd.concat([raw,raw.iloc[[0]]],ignore_index=True))

    def test_calendar_gap_and_future_label_join(self):
        from forecast.data import clean_source
        from forecast.features import build_origin_features, make_samples
        clean,_=clean_source(raw_fixture())
        features,schema=build_origin_features(clean)
        march=features.loc[features.origin.eq(pd.Timestamp('2025-03-01'))].iloc[0]
        self.assertTrue(np.isnan(march.sessions_daily_lag1))
        self.assertAlmostEqual(march.sessions_daily_lag2,100/31)
        samples=make_samples(features,clean,2)
        jan=samples.loc[samples.origin.eq(pd.Timestamp('2025-01-01'))].iloc[0]
        self.assertEqual(jan.target,pd.Timestamp('2025-03-01'))
        self.assertEqual(jan.y_units,30)
        self.assertNotIn('y_units',schema['core'])

    def test_future_perturbation_cannot_change_past_features(self):
        from forecast.data import clean_source
        from forecast.features import build_origin_features
        raw=raw_fixture(); clean,_=clean_source(raw)
        a,_=build_origin_features(clean)
        raw.loc[raw['日期'].str.startswith('2025-05'),'销量']=999999
        changed,_=clean_source(raw); b,_=build_origin_features(changed)
        pd.testing.assert_frame_equal(a[a.origin.le('2025-03-01')].reset_index(drop=True),
                                      b[b.origin.le('2025-03-01')].reset_index(drop=True))

    def test_horizon_training_cutoff_and_year_reference(self):
        from forecast.data import clean_source
        from forecast.features import build_origin_features, make_samples, training_rows
        raw=raw_fixture()
        x=raw.iloc[[0]].copy();x['日期']='2026-01-01~2026-01-31';x['销量']=20
        raw=pd.concat([raw,x],ignore_index=True)
        clean,_=clean_source(raw);f,_=build_origin_features(clean)
        s=make_samples(f,clean,3)
        rows=training_rows(s,pd.Timestamp('2025-04-01'))
        self.assertTrue(rows.target.le('2025-04-01').all())
        self.assertTrue((rows.origin < rows.target).all())
        # Target Jan 2026 from Oct 2025 must use Jan 2025, not Oct 2024.
        raw=raw_fixture();x=raw.iloc[[0]].copy();x['日期']='2025-10-01~2025-10-31'
        clean,_=clean_source(pd.concat([raw,x],ignore_index=True));f,_=build_origin_features(clean)
        s=make_samples(f,clean,3)
        october=s.loc[s.origin.eq(pd.Timestamp('2025-10-01'))].iloc[0]
        self.assertAlmostEqual(october.same_month_last_year_sales_daily,10/31)


if __name__=='__main__': unittest.main()
