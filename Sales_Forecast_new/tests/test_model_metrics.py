import tempfile
import unittest
from pathlib import Path
import numpy as np
import pandas as pd


class ModelMetricTests(unittest.TestCase):
    def sample(self):
        n=40
        return pd.DataFrame({'site':['US']*n,'shop':['a']*n,'x':np.arange(n,dtype=float),
            'target_days':[30.]*n,'y_units':np.arange(n)%4,
            'y_sessions':[2.]*n,'y_cvr':(np.arange(n)%4)/2})

    def test_rate_exposure_zeros_and_over_one(self):
        from forecast.model import ForecastModel, target_and_weight
        d=self.sample(); y,w,mask=target_and_weight(d,'cvr')
        self.assertEqual(y.max(),1.5)
        self.assertEqual(y.min(),0)
        np.testing.assert_array_equal(w,np.full(len(d),2.))
        model=ForecastModel('cvr',['site','shop','x'],{'max_iter':5,'min_samples_leaf':3}).fit(d)
        self.assertTrue(np.isfinite(model.predict(d)).all())
        self.assertTrue((model.predict(d)>=0).all())

    def test_prediction_ignores_actual_target_and_round_trips(self):
        from forecast.model import ForecastModel
        d=self.sample()
        model=ForecastModel('sessions',['site','shop','x'],{'max_iter':5,'min_samples_leaf':3}).fit(d)
        before=model.predict(d)
        changed=d.copy();changed['y_sessions']=999999;changed['y_units']=999999;changed['y_cvr']=999
        np.testing.assert_allclose(before,model.predict(changed))
        changed['shop']='unseen';self.assertTrue(np.isfinite(model.predict(changed)).all())
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'model.joblib';model.save(path)
            restored=ForecastModel.load(path)
            np.testing.assert_array_equal(before,restored.predict(d))

    def test_zero_actual_group_and_missing_label_are_distinct(self):
        from forecast.evaluate import score
        result=score(np.array([0.,np.nan]),np.array([5.,999.]))
        self.assertIsNone(result['wape'])
        self.assertEqual(result['n'],1)
        self.assertEqual(result['mae'],5.)

    def test_nonfinite_prediction_is_not_silently_dropped(self):
        from forecast.evaluate import score
        with self.assertRaisesRegex(ValueError,'prediction'):
            score(np.array([1.,2.]),np.array([1.,np.nan]))

    def test_weighted_total_wape_not_mean_of_monthly_percentages(self):
        from forecast.evaluate import score
        result=score(np.array([10.,100.]),np.array([20.,100.]))
        self.assertAlmostEqual(result['wape'],10/110)
        self.assertAlmostEqual(result['bias'],10/110)


if __name__=='__main__': unittest.main()
