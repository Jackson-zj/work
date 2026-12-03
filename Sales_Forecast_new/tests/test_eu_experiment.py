import unittest
import tempfile
from pathlib import Path
import pandas as pd


class EUExperimentTests(unittest.TestCase):
    def test_training_orchestration_change_invalidates_experiment_cache(self):
        from forecast.eu_experiment import experiment_fingerprint
        with tempfile.TemporaryDirectory() as tmp:
            directory=Path(tmp)
            for name in ['data.py','features.py','model.py','region_rules.py','run.py']:
                (directory/name).write_text('before',encoding='utf-8')
            before=experiment_fingerprint([],directory)
            (directory/'run.py').write_text('changed training label cutoff',encoding='utf-8')
            self.assertNotEqual(before,experiment_fingerprint([],directory))

    def test_selection_is_fixed_flow_only_and_separate_by_horizon(self):
        from forecast.eu_experiment import choose_rules
        metrics=pd.DataFrame({'horizon':[1,1,1,2,2,2],
            'method':['last__fixed_cvr','weighted3__model_cvr','direct']*2,
            'wape':[.3,.2,.1,.2,.3,.1]})
        s=choose_rules(metrics)
        self.assertEqual(s['1']['selected'],'weighted3__model_cvr')
        self.assertEqual(s['2']['selected'],'last__fixed_cvr')
        self.assertEqual(s['1']['fixed_cvr'],'last__fixed_cvr')

    def test_comparison_aggregates_europe_and_requires_same_actuals(self):
        from forecast.eu_report import previous_comparison
        prev=pd.DataFrame({'asin':['A','A','B'],'sku':['S','S','T'],'site':['DE','FR','US'],
            'origin':[pd.Timestamp('2026-04-01')]*3,'target':[pd.Timestamp('2026-05-01')]*3,'horizon':[1]*3,
            'y_units':[10.,20.,30.],'direct_selected':[20.,10.,40.],
            'split_pure':[20.,10.,40.],'baseline_split':[20.,10.,40.]})
        now=pd.DataFrame({'asin':['A','B'],'sku':['S','T'],'site':['DE','US'],
            'origin':[pd.Timestamp('2026-04-01')]*2,'target':[pd.Timestamp('2026-05-01')]*2,'horizon':[1]*2,
            'y_units':[30.,99.],'selected_fixed':[30.,99.],'direct':[30.,99.],
            'learned_both_raw':[30.,99.],'learned_both':[30.,99.]})
        metrics,coverage=previous_comparison(prev,now)
        store=metrics[metrics.method.eq('previous_store_direct')].iloc[0]
        grouped=metrics[metrics.method.eq('previous_aggregated_direct')].iloc[0]
        self.assertAlmostEqual(store.wape,20/30)
        self.assertEqual(grouped.wape,0.)
        self.assertEqual(coverage.iloc[0].comparable_keys,1)


if __name__=='__main__':unittest.main()
