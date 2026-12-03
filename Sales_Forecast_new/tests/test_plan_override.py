import unittest
import pandas as pd


class PlanOverrideTests(unittest.TestCase):
    def forecast(self):
        return pd.DataFrame({'shop':['a:US'],'asin':['A'],'origin':['2026-10-01'],
            'horizon':[2],'predicted_sessions':[100.], 'predicted_unit_cvr':[.1],'forecast_units':[10.]})

    def test_partial_override_keeps_model_values_and_recomputes_product(self):
        from forecast.plan import apply_plans
        plan=pd.DataFrame({'shop':['a:US'],'asin':['A'],'origin':['2026-10-01'],
            'horizon':[2],'planned_sessions':[200.],'plan_reason':['campaign']})
        result=apply_plans(self.forecast(),plan)
        self.assertEqual(result.iloc[0].model_sessions,100.)
        self.assertEqual(result.iloc[0].model_forecast_units,10.)
        self.assertEqual(result.iloc[0].forecast_units,20.)
        self.assertEqual(result.iloc[0].predicted_unit_cvr,.1)

    def test_unknown_or_duplicate_keys_rejected(self):
        from forecast.plan import apply_plans
        plan=pd.DataFrame({'shop':['a:US'],'asin':['other'],'origin':['2026-10-01'],
            'horizon':[2],'planned_sessions':[200.],'plan_reason':['campaign']})
        with self.assertRaisesRegex(ValueError,'unknown'):
            apply_plans(self.forecast(),plan)
        plan['asin']='A'
        with self.assertRaisesRegex(ValueError,'duplicate'):
            apply_plans(self.forecast(),pd.concat([plan,plan]))

    def test_zero_rate_valid_but_negative_plan_rejected(self):
        from forecast.plan import apply_plans
        plan=pd.DataFrame({'shop':['a:US'],'asin':['A'],'origin':['2026-10-01'],
            'horizon':[2],'planned_unit_cvr':[0.],'plan_reason':['paused']})
        self.assertEqual(apply_plans(self.forecast(),plan).iloc[0].forecast_units,0.)
        plan['planned_unit_cvr']=-.1
        with self.assertRaisesRegex(ValueError,'negative'):
            apply_plans(self.forecast(),plan)


if __name__=='__main__': unittest.main()
