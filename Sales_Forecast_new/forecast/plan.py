"""Apply recorded advertising-team component plans without retraining."""
from pathlib import Path
import argparse
import numpy as np
import pandas as pd

KEYS=['shop','asin','origin','horizon']


def apply_plans(forecasts: pd.DataFrame, plans: pd.DataFrame):
    f=forecasts.copy();p=plans.copy()
    for frame in [f,p]:
        if not all(k in frame for k in KEYS): raise ValueError('plan keys required: '+','.join(KEYS))
        if frame[KEYS].isna().any().any(): raise ValueError('missing plan key')
        frame['origin']=pd.to_datetime(frame.origin,errors='raise').dt.strftime('%Y-%m-%d')
        h=pd.to_numeric(frame.horizon,errors='raise')
        if not h.isin([1,2,3]).all():raise ValueError('horizon must be 1,2,3')
        frame['horizon']=h.astype(int)
        if frame.duplicated(KEYS).any():raise ValueError('duplicate prediction/plan keys')
    for col in ['planned_sessions','planned_unit_cvr']:
        if col not in p:p[col]=np.nan
        p[col]=pd.to_numeric(p[col],errors='raise')
        if p[col].lt(0).any() or np.isinf(p[col].to_numpy(dtype=float)).any():
            raise ValueError('negative or nonfinite plan value')
    active=p[['planned_sessions','planned_unit_cvr']].notna().any(axis=1)
    if not active.all():raise ValueError('each plan row must supply a component')
    if 'plan_reason' not in p or p.plan_reason.fillna('').astype(str).str.strip().eq('').any():
        raise ValueError('plan_reason is required')
    known=p[KEYS].merge(f[KEYS],on=KEYS,how='left',indicator=True,validate='one_to_one')
    if known['_merge'].ne('both').any():raise ValueError('unknown plan keys')
    # Never discard or overwrite a prior override silently: take the unadjusted original forecast as input.
    if any(c in f for c in ['model_sessions','planned_sessions']):raise ValueError('input already contains plan adjustments')
    f['model_sessions']=f.predicted_sessions
    f['model_unit_cvr']=f.predicted_unit_cvr
    f['model_forecast_units']=f.forecast_units
    f=f.merge(p[KEYS+['planned_sessions','planned_unit_cvr','plan_reason']],on=KEYS,how='left',validate='one_to_one')
    f['predicted_sessions']=f.planned_sessions.fillna(f.predicted_sessions)
    f['predicted_unit_cvr']=f.planned_unit_cvr.fillna(f.predicted_unit_cvr)
    f['forecast_units']=f.predicted_sessions*f.predicted_unit_cvr
    f['plan_applied']=f[['planned_sessions','planned_unit_cvr']].notna().any(axis=1)
    f['plan_applied_at_utc']=pd.Timestamp.now(tz='UTC').isoformat()
    return f


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True);parser.add_argument('--plans',required=True);parser.add_argument('--output',required=True)
    args=parser.parse_args();source=Path(args.input).resolve();plans=Path(args.plans).resolve();target=Path(args.output).resolve()
    if target in [source,plans]:raise ValueError('output must not overwrite input or plan')
    result=apply_plans(pd.read_csv(source),pd.read_csv(plans))
    target.parent.mkdir(parents=True,exist_ok=True);result.to_csv(target,index=False,encoding='utf-8-sig')
    print('Plan applied:',int(result.plan_applied.sum()),'rows; output:',target)


if __name__=='__main__':main()
