from pathlib import Path
import os
os.environ.setdefault('LOKY_MAX_CPU_COUNT','4')
import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from threadpoolctl import threadpool_limits


def target_and_weight(samples: pd.DataFrame, kind: str):
    if kind=='cvr':
        mask=samples.y_sessions.gt(0)&samples.y_cvr.notna()&samples.y_units.ge(0)
        y=samples.loc[mask,'y_cvr'].to_numpy(dtype=float)
        w=samples.loc[mask,'y_sessions'].to_numpy(dtype=float)
    elif kind in ['sessions','units']:
        col='y_'+kind
        mask=samples[col].ge(0)&samples.target_days.gt(0)
        y=(samples.loc[mask,col]/samples.loc[mask,'target_days']).to_numpy(dtype=float)
        w=samples.loc[mask,'target_days'].to_numpy(dtype=float)
    else: raise ValueError('unknown model kind')
    return y,w,mask


class ForecastModel:
    def __init__(self,kind,features,params=None):
        if any(x.startswith('y_') or x in ['target','origin','base_sessions','base_cvr'] for x in features):
            raise ValueError('target or label columns cannot be features')
        self.kind=kind;self.features=list(features);self.params=params or {}

    def matrix(self,samples):
        arrays=[]
        for col in self.active_features:
            if col in self.categories:
                values=samples[col].astype('string').map(self.categories[col]).to_numpy(dtype=float,na_value=np.nan)
            else:
                values=pd.to_numeric(samples[col],errors='coerce').to_numpy(dtype=float,na_value=np.nan)
            arrays.append(values)
        return np.column_stack(arrays)

    def fit(self,samples):
        y,w,mask=target_and_weight(samples,self.kind)
        if not len(y): raise ValueError('No valid training labels for '+self.kind)
        train=samples.loc[mask]
        self.categories={};self.active_features=[]
        for col in self.features:
            if col in ['site','shop']:
                values=sorted(train[col].dropna().astype(str).unique())
                if len(values)>255: continue
                self.categories[col]={v:i for i,v in enumerate(values)}
            self.active_features.append(col)
        self.fit_rows=len(train)
        self.max_training_target=str(train.target.max()) if 'target' in train else None
        self.constant=None
        if np.all(y==0):
            self.constant=0.;self.estimator=None;return self
        options=dict(loss='poisson',learning_rate=.07,max_iter=100,max_leaf_nodes=15,
            min_samples_leaf=50,l2_regularization=15.,early_stopping=False,random_state=20261116,
            categorical_features=[c in self.categories for c in self.active_features])
        options.update(self.params)
        self.estimator=HistGradientBoostingRegressor(**options)
        # Keep exposure weights on their original scale so L2 has one documented, stable interpretation.
        with threadpool_limits(limits=4):
            self.estimator.fit(self.matrix(train),y,sample_weight=w)
        return self

    def predict(self,samples):
        if self.constant is not None:
            result=np.full(len(samples),self.constant)
        else:
            with threadpool_limits(limits=4):
                result=self.estimator.predict(self.matrix(samples))
        if self.kind in ['units','sessions']:
            result=result*samples.target_days.to_numpy(dtype=float)
        if not np.isfinite(result).all(): raise ValueError('nonfinite model prediction')
        return np.maximum(result,0.)

    def save(self,path):
        path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);joblib.dump(self,path)

    @staticmethod
    def load(path): return joblib.load(path)
