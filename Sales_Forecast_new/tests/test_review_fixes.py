import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import pandas as pd


class ReviewFixTests(unittest.TestCase):
    def test_component_flow_score_includes_zero_actual_sessions(self):
        from forecast.evaluate import component_diagnostics
        f=pd.DataFrame({'y_sessions':[100.,0.],'y_units':[10.,0.],'y_cvr':[.1,float('nan')],
            'flow':[100.,1000.],'rate':[.1,.1]})
        r=component_diagnostics(f,'flow','rate')
        self.assertEqual(r['sessions']['n'],2)
        self.assertEqual(r['sessions']['wape'],10.)
        self.assertEqual(r['oracle_rows'],1)

    def test_cleaning_code_change_invalidates_cached_monthly(self):
        import forecast.data as module
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'data').mkdir()
            pd.DataFrame({'日期':['2025-01-01~2025-01-31'],'ASIN':['A'],'店铺/站点':['a:US'],
                '销量':[10.],'Sessions-Total':[100.]}).to_excel(root/'data/a.xlsx',index=False)
            a,_,_=module.load_source(root,root/'cache')
            original=module.clean_source
            def changed(raw):
                d,q=original(raw);d['units']=d.units*2
                return d,q
            with patch.object(module,'clean_source',changed):
                b,_,_=module.load_source(root,root/'cache')
            self.assertEqual(a.units.iloc[0],10.)
            self.assertEqual(b.units.iloc[0],20.)

    def test_stability_group_requires_origin_coverage_and_no_future_actual(self):
        from forecast.evaluate import stability_groups
        f=pd.DataFrame({'sessions_daily_mean3':[10.,10.,10.], 'sessions_daily_std3':[1.,7.,1.],
            'sessions_daily_count3':[3.,3.,1.], 'unit_cvr_mean3':[.1,.1,.1],
            'unit_cvr_std3':[.01,.07,.01],'unit_cvr_count3':[3.,3.,1.],
            'y_units':[999.,0.,5.]})
        a=stability_groups(f)
        self.assertEqual(a.flow_stability.tolist(),['stable','volatile','insufficient'])
        self.assertEqual(a.cvr_stability.tolist(),['stable','volatile','insufficient'])
        f['y_units']=0.;b=stability_groups(f)
        pd.testing.assert_frame_equal(a,b)


if __name__=='__main__':unittest.main()
