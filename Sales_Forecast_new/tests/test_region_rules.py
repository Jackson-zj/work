import unittest
import numpy as np
import pandas as pd


class RegionRulesTests(unittest.TestCase):
    def source(self):
        from forecast.data import clean_source
        raw=pd.DataFrame({'日期':['2026-01-01~2026-01-31']*3,
            '店铺/站点':['a:DE','a:FR','a:US'],'ASIN':['A']*3,'SKU':['S']*3,'MSKU':['x','y','z'],
            '销量':[10.,20.,30.],'订单量':[10.,20.,30.], 'Sessions-Total':[100.,200.,300.]})
        return clean_source(raw)[0]

    def test_europe_aggregates_before_recomputing_rate(self):
        from forecast.region_rules import aggregate_regions
        d,q=aggregate_regions(self.source())
        self.assertEqual(len(d),2)
        eu=d.loc[d.site.eq('DE')].iloc[0]
        self.assertEqual(eu.units,30.)
        self.assertEqual(eu.sessions,300.)
        self.assertAlmostEqual(eu.unit_cvr,.1)
        self.assertEqual(eu.member_rows,2)

    def test_partial_sessions_not_treated_as_complete(self):
        from forecast.region_rules import aggregate_regions
        source=self.source();source.loc[source.site.eq('FR'),'sessions']=np.nan
        d,_=aggregate_regions(source)
        eu=d[d.site.eq('DE')].iloc[0]
        self.assertTrue(np.isnan(eu.sessions))
        self.assertTrue(np.isnan(eu.unit_cvr))
        self.assertEqual(eu.sessions_observed,100.)
        self.assertEqual(eu.units,30.)

    def test_sku_history_is_not_merged_across_products(self):
        from forecast.region_rules import aggregate_regions
        source=self.source();source.loc[source.site.eq('FR'),'sku']='OTHER'
        d,_=aggregate_regions(source)
        self.assertEqual(len(d[d.site.eq('DE')]),2)
        self.assertFalse(d.duplicated(['shop','asin','month']).any())

    def test_partial_units_stay_unknown_but_observed_units_are_conserved(self):
        from forecast.region_rules import aggregate_regions
        source=self.source();source.loc[source.site.eq('FR'),'units']=np.nan
        d,q=aggregate_regions(source)
        eu=d[d.site.eq('DE')].iloc[0]
        self.assertTrue(np.isnan(eu.units))
        self.assertEqual(eu.units_observed,10.)
        self.assertEqual(d.units_observed.sum(),source.units.sum())
        self.assertEqual(q['known_units_in_incomplete_labels'],10.)

    def test_rules_use_daily_rates_target_year_reference_and_fixed_formula(self):
        from forecast.region_rules import fixed_flow_rules
        s=pd.DataFrame({'target_days':[30.], 'sessions_daily_lag0':[10.],
            'sessions_daily_lag1':[20.], 'sessions_daily_lag2':[30.],
            'sessions_daily_lag12':[5.], 'same_month_last_year_sessions_daily':[10.]})
        r=fixed_flow_rules(s)
        self.assertEqual(r['last'].iloc[0],300.)
        self.assertAlmostEqual(r['weighted3'].iloc[0],(10*3+20*2+30)/6*30)
        self.assertEqual(r['median3'].iloc[0],600.)
        self.assertAlmostEqual(r['seasonal'].iloc[0],300*np.sqrt(2))

    def test_route_missing_zero_and_normal_without_target_actual(self):
        from forecast.region_rules import route_components
        s=pd.DataFrame({'sessions_daily_lag0':[np.nan,0.,0.,10.],
            'sales_daily_lag0':[2.,0.,2.,1.],'target_days':[30.]*4,'stable_cvr':[.1]*4})
        f,c,status=route_components(s,np.full(4,1000.),np.full(4,.2))
        np.testing.assert_allclose(f*c,[60.,0.,60.,200.])
        self.assertEqual(list(status),['sales_fallback','zero_hold','sales_fallback','normal'])


if __name__=='__main__':unittest.main()
