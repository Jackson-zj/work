import numpy as np
import pandas as pd

YEAR_FEATURES=['same_month_last_year_sales_daily','same_month_last_year_sessions_daily','same_month_last_year_unit_cvr']


def build_origin_features(d: pd.DataFrame):
    d=d.sort_values(['shop','asin','month']).reset_index(drop=True).copy()
    idx=pd.MultiIndex.from_frame(d[['shop','asin','month']])
    def lag(values,k):
        dates=d.month-pd.DateOffset(months=k)
        query=pd.MultiIndex.from_arrays([d.shop,d.asin,dates])
        return pd.Series(values.to_numpy(),index=idx).reindex(query).to_numpy(dtype=float)
    f={c:d[c].to_numpy() for c in ['shop','asin','site','msku','sku','category']}
    f['origin']=d.month.to_numpy()
    core=['site','shop'];extended=[]
    fields={'sessions_daily':d.sessions/d.days,'sales_daily':d.units/d.days,
            'orders_daily':d.orders/d.days,'unit_cvr':d.unit_cvr}
    for name,values in fields.items():
        for k in range(13):
            col=f'{name}_lag{k}';f[col]=lag(values,k);core.append(col)
    for name in ['sessions_daily','sales_daily','unit_cvr']:
        for window in [3,6]:
            arr=np.column_stack([f[f'{name}_lag{k}'] for k in range(window)])
            count=np.isfinite(arr).sum(axis=1)
            mean=np.divide(np.nansum(arr,axis=1),count,out=np.full(len(d),np.nan),where=count>0)
            var=np.divide(np.nansum((arr-mean[:,None])**2,axis=1),count,out=np.full(len(d),np.nan),where=count>0)
            for suffix,values in [('mean',mean),('std',np.sqrt(var)),('count',count)]:
                col=f'{name}_{suffix}{window}';f[col]=values;core.append(col)
        for suffix,denom in [('recent_ratio',f[f'{name}_mean3']),('yoy_ratio',f[f'{name}_lag12'])]:
            num=f[f'{name}_lag0'];col=f'{name}_{suffix}'
            f[col]=np.divide(num,denom,out=np.full(len(d),np.nan),where=np.asarray(denom)>0);core.append(col)
    # Group priors are cumulative only through each row's origin.
    ok=d.sessions.gt(0)&d.units.notna()
    tmp=d[['site','month']].copy();tmp['u']=d.units.where(ok,0);tmp['s']=d.sessions.where(ok,0)
    monthly=tmp.groupby(['site','month'])[['u','s']].sum()
    allidx=pd.MultiIndex.from_product([sorted(d.site.unique()),pd.date_range(d.month.min(),d.month.max(),freq='MS')],names=['site','month'])
    cum=monthly.reindex(allidx,fill_value=0).groupby(level=0).cumsum()
    rates=(cum.u/cum.s.where(cum.s.gt(0))).fillna(.05)
    f['site_prior_cvr']=rates.reindex(pd.MultiIndex.from_arrays([d.site,d.month])).to_numpy()
    core.append('site_prior_cvr')
    units=np.column_stack([lag(d.units.where(ok),k) for k in range(3)])
    sessions=np.column_stack([lag(d.sessions.where(ok),k) for k in range(3)])
    weights=np.array([3.,2.,1.])
    f['weighted_sessions3']=np.nansum(sessions*weights,axis=1)
    f['stable_cvr']=(np.nansum(units*weights,axis=1)+300*f['site_prior_cvr'])/(f['weighted_sessions3']+300)
    for window in [3,6]:
        u=np.column_stack([lag(d.units.where(ok),k) for k in range(window)])
        s=np.column_stack([lag(d.sessions.where(ok),k) for k in range(window)])
        denominator=np.nansum(s,axis=1)
        col=f'pooled_cvr{window}'
        f[col]=np.divide(np.nansum(u,axis=1),denominator,out=np.full(len(d),np.nan),where=denominator>0);core.append(col)
    core+=['weighted_sessions3','stable_cvr']
    groups=d.groupby(['shop','asin'])
    f['observed_months']=groups.cumcount().to_numpy()+1
    first=groups.month.transform('min')
    f['months_since_first_seen']=((d.month.dt.year-first.dt.year)*12+d.month.dt.month-first.dt.month).to_numpy()
    f['missing_history_months']=f['months_since_first_seen']+1-f['observed_months']
    core+=['observed_months','months_since_first_seen','missing_history_months']
    for name in ['price','ad_clicks','ad_impressions','ad_cost','ad_orders']:
        vals=d[name] if name=='price' else d[name]/d.days
        for k in [0,1,2]:
            col=f'{name}_lag{k}';f[col]=lag(vals,k);extended.append(col)
    for name,values in [('ad_cpc',d.ad_cost/d.ad_clicks.where(d.ad_clicks.gt(0))),
                        ('ad_ctr',d.ad_clicks/d.ad_impressions.where(d.ad_impressions.gt(0))),
                        ('ad_cvr',d.ad_orders/d.ad_clicks.where(d.ad_clicks.gt(0)))]:
        f[name+'_lag0']=lag(values,0);extended.append(name+'_lag0')
    frame=pd.DataFrame(f).replace([np.inf,-np.inf],np.nan)
    calendar=['target_days','target_month_sin','target_month_cos','target_month','time_index']
    schema={'core':core+YEAR_FEATURES+calendar,'extended':core+extended+YEAR_FEATURES+calendar}
    # Sales ablation excludes all individual order/unit/cvr history; only flow + calendar + site prior remain.
    schema['no_sales']=[c for c in schema['core'] if not any(x in c for x in ['sales','orders','unit_cvr','stable_cvr','pooled_cvr'])]
    schema['descriptions']={'cutoff':'Every feature uses observations at or before origin.',
        'year_reference':'Target month one year earlier; calendar aligned.',
        'no_sales':'Removes individual sales/order/rate history; group conversion prior retained.'}
    return frame,schema


def make_samples(features: pd.DataFrame, d: pd.DataFrame, horizon: int):
    if horizon not in [1,2,3]: raise ValueError('horizon must be 1,2,3')
    s=features.copy();s['horizon']=horizon;s['target']=s.origin+pd.DateOffset(months=horizon)
    s['target_days']=s.target.dt.days_in_month.astype(float)
    s['target_month']=s.target.dt.month.astype(float)
    s['target_month_sin']=np.sin(2*np.pi*s.target_month/12)
    s['target_month_cos']=np.cos(2*np.pi*s.target_month/12)
    s['time_index']=(s.target.dt.year-2024)*12+s.target.dt.month
    for name,col in zip(YEAR_FEATURES,['sales_daily','sessions_daily','unit_cvr']):
        s[name]=s[f'{col}_lag{12-horizon}']
    labels=d[['shop','asin','month','units','sessions','unit_cvr']].rename(columns={
        'month':'target','units':'y_units','sessions':'y_sessions','unit_cvr':'y_cvr'})
    s=s.merge(labels,on=['shop','asin','target'],how='left',validate='one_to_one')
    base=s.sessions_daily_lag0.fillna(s.sessions_daily_mean3).fillna(0)*s.target_days
    s['base_sessions']=base
    s['base_cvr']=s.stable_cvr
    s['baseline_last']=s.sales_daily_lag0.fillna(0)*s.target_days
    s['baseline_seasonal']=s.same_month_last_year_sales_daily.fillna(s.sales_daily_lag0).fillna(0)*s.target_days
    # Missing/zero traffic with actual origin sales is explicitly direct-sales fallback for rule only.
    s['baseline_split']=s.base_sessions*s.base_cvr
    fallback=s.sessions_daily_lag0.isna() | (s.sessions_daily_lag0.eq(0)&s.sales_daily_lag0.gt(0))
    s.loc[fallback,'base_sessions']=np.divide(s.loc[fallback,'baseline_last'],s.loc[fallback,'base_cvr'],
        out=np.zeros(int(fallback.sum())),where=s.loc[fallback,'base_cvr'].gt(0))
    s.loc[fallback,'baseline_split']=s.loc[fallback,'baseline_last']
    s['rule_fallback']=fallback
    return s


def training_rows(samples: pd.DataFrame, cutoff: pd.Timestamp):
    return samples.loc[samples.target.le(cutoff)&samples.y_units.notna()].copy()
