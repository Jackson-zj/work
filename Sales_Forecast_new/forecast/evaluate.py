import numpy as np
import pandas as pd


def score(actual,predicted):
    a=np.asarray(actual,dtype=float);p=np.asarray(predicted,dtype=float)
    mask=np.isfinite(a)
    if not np.isfinite(p[mask]).all(): raise ValueError('nonfinite prediction for known actual')
    a=a[mask];p=p[mask]
    total=float(a.sum());error=p-a
    return {'n':len(a),'actual_units':total,'predicted_units':float(p.sum()),
        'absolute_error':float(np.abs(error).sum()),
        'wape':float(np.abs(error).sum()/total) if total else None,
        'bias':float(error.sum()/total) if total else None,
        'mae':float(np.abs(error).mean()) if len(a) else None}


def metrics_table(predictions,methods,group_columns):
    records=[]
    if group_columns:
        groups=predictions.groupby(group_columns,dropna=False)
    else: groups=[((),predictions)]
    for keys,group in groups:
        if not isinstance(keys,tuple): keys=(keys,)
        tags={k:str(v) if isinstance(v,pd.Timestamp) else v for k,v in zip(group_columns,keys)}
        for method in methods:
            records.append({**tags,'method':method,**score(group.y_units,group[method])})
    return pd.DataFrame(records)


def aggregate_score(predictions,method,keys):
    known=predictions[predictions.y_units.notna()]
    aggregated=known.groupby(keys,dropna=False)[['y_units',method]].sum()
    return score(aggregated.y_units,aggregated[method])


def component_diagnostics(frame,sessions_col,cvr_col):
    flow_labels=frame[frame.y_sessions.ge(0)]
    valid=frame[frame.y_sessions.gt(0)&frame.y_cvr.notna()]
    rate_error=np.abs(valid[cvr_col]-valid.y_cvr)
    return {'n':len(valid),'oracle_rows':len(valid),'flow_label_rows':len(flow_labels),
        'sessions':score(flow_labels.y_sessions,flow_labels[sessions_col]),
        'sessions_weighted_cvr_mae':float((rate_error*valid.y_sessions).sum()/valid.y_sessions.sum()) if len(valid) else None,
        'oracle_actual_cvr':score(valid.y_units,valid[sessions_col]*valid.y_cvr),
        'oracle_actual_sessions':score(valid.y_units,valid.y_sessions*valid[cvr_col]),
        'both_predicted':score(valid.y_units,valid[sessions_col]*valid[cvr_col])}


def stability_groups(frame):
    result=pd.DataFrame(index=frame.index)
    for prefix,label in [('sessions_daily','flow_stability'),('unit_cvr','cvr_stability')]:
        mean=frame[prefix+'_mean3'].to_numpy(dtype=float)
        std=frame[prefix+'_std3'].to_numpy(dtype=float)
        count=frame[prefix+'_count3'].to_numpy(dtype=float)
        cv=np.divide(std,mean,out=np.full(len(frame),np.nan),where=mean>0)
        cv[(mean==0)&(std==0)]=0.
        enough=(count>=3)&np.isfinite(cv)
        result[label]=np.select([~enough,cv<=.2,cv<=.5],['insufficient','stable','moderate'],default='volatile')
    return result
