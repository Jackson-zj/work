"""Explicit regional aggregation, fixed traffic estimators and origin-only routing."""
import numpy as np
import pandas as pd

CONTINENTAL_EU={'DE','FR','ES','IT','NL'}
FLOW_RULES=['last','weighted3','median3','seasonal']


def aggregate_regions(source):
    d=source.copy()
    unknown=set(d.site.dropna().unique())-CONTINENTAL_EU-{'US','UK'}
    if unknown:raise ValueError('unknown region mapping: '+str(sorted(unknown)))
    bad=d.sku.isna()|d.sku.isin(['','-'])
    quality={'input_rows':len(d),'excluded_sku_rows':int(bad.sum()),
             'excluded_sku_units':float(d.loc[bad,'units'].sum())}
    d=d.loc[~bad].copy()
    d['region']=d.site.where(d.site.isin(['US','UK']),'DE')
    d['flow_conflict']=d.sessions.eq(0)&d.units.gt(0)
    keys=['region','asin','sku','month'];g=d.groupby(keys,dropna=False,sort=True)
    totals=g[['units','orders','ad_clicks','ad_impressions','ad_cost','ad_orders','refunds']].sum(min_count=1)
    totals['member_rows']=g.size()
    totals['sessions_observed']=g.sessions.sum(min_count=1)
    totals['known_session_members']=g.sessions.count()
    totals['known_unit_members']=g.units.count()
    totals['units_observed']=totals.units
    totals['flow_conflict']=g.flow_conflict.max()
    totals['flow_complete']=totals.known_session_members.eq(totals.member_rows)&~totals.flow_conflict
    totals['sessions']=totals.sessions_observed.where(totals.flow_complete)
    totals.loc[totals.known_unit_members.ne(totals.member_rows),'units']=np.nan
    # Metadata does not provide a future feature: use origin-month rows only.
    totals['category']=g.category.first()
    totals['source_file']=g.source_file.first()
    price_ok=d.price.notna()&d.units.gt(0)
    d['_price_numerator']=(d.price*d.units).where(price_ok,0)
    d['_price_weight']=d.units.where(price_ok,0)
    pg=d.groupby(keys,dropna=False,sort=True)
    denominator=pg['_price_weight'].sum()
    totals['price']=(pg['_price_numerator'].sum()/denominator.where(denominator.gt(0))).fillna(g.price.mean())
    for col in ['buybox','rating','reviews']:
        totals[col]=g[col].mean()
    a=totals.reset_index().rename(columns={'region':'site'})
    a['shop']=a.site.astype(str)+'::'+a.sku.astype(str)
    a['msku']='-'
    a['days']=a.month.dt.days_in_month.astype(float)
    a['unit_cvr']=a.units/a.sessions.where(a.sessions.gt(0))
    a['export_cvr']=a.unit_cvr
    a['ad_cost_raw']=-a.ad_cost
    if a.duplicated(['shop','asin','month']).any():raise AssertionError('region product collision')
    quality.update({'aggregated_rows':len(a),'partial_flow_rows':int((a.known_session_members.gt(0)&a.known_session_members.lt(a.member_rows)).sum()),
        'complete_flow_rows':int(a.flow_complete.sum()),'unknown_or_conflicting_flow_rows':int((~a.flow_complete).sum()),
        'units_before':float(d.units.sum()),'units_after':float(a.units.sum()),
        'units_observed_after':float(a.units_observed.sum()),
        'incomplete_unit_label_rows':int(a.known_unit_members.ne(a.member_rows).sum()),
        'known_units_in_incomplete_labels':float(a.loc[a.known_unit_members.ne(a.member_rows),'units_observed'].sum()),
        'sites':sorted(a.site.unique())})
    np.testing.assert_allclose(a.units_observed.sum(),d.units.sum())
    return a.sort_values(['shop','asin','month']).reset_index(drop=True),quality


def fixed_flow_rules(samples):
    columns=[f'sessions_daily_lag{k}' for k in range(3)]
    x=samples[columns].to_numpy(dtype=float)
    weights=np.array([3.,2.,1.]);mask=np.isfinite(x)
    numerator=np.nansum(x*weights,axis=1);denominator=(mask*weights).sum(axis=1)
    weighted=np.divide(numerator,denominator,out=np.full(len(samples),np.nan),where=denominator>0)
    last=x[:,0]
    base=samples.sessions_daily_lag12.to_numpy(dtype=float)
    seasonal=samples.same_month_last_year_sessions_daily.to_numpy(dtype=float)
    ratio=np.divide(seasonal,base,out=np.ones(len(samples)),where=(base>0)&np.isfinite(seasonal))
    multiplier=np.sqrt(np.clip(ratio,.5,2.))
    days=samples.target_days.to_numpy(dtype=float)
    return pd.DataFrame({'last':last*days,'weighted3':weighted*days,
        'median3':samples[columns].median(axis=1,skipna=True).to_numpy()*days,
        'seasonal':last*multiplier*days},index=samples.index)


def route_components(samples,flow,rate):
    flow=np.asarray(flow,dtype=float).copy();rate=np.asarray(rate,dtype=float).copy()
    origin_flow=samples.sessions_daily_lag0.to_numpy(dtype=float)
    origin_units=samples.sales_daily_lag0.to_numpy(dtype=float)
    missing=~np.isfinite(origin_flow)|((origin_flow==0)&(origin_units>0))
    zero=(origin_flow==0)&(origin_units==0)
    status=np.select([missing,zero],['sales_fallback','zero_hold'],default='normal')
    baseline=np.nan_to_num(origin_units,nan=0.)*samples.target_days.to_numpy(dtype=float)
    c=samples.stable_cvr.to_numpy(dtype=float)
    c=np.where(np.isfinite(c)&(c>0),c,.05)
    rate[missing]=c[missing]
    flow[missing]=baseline[missing]/c[missing]
    flow[zero]=0.
    if not (np.isfinite(flow).all() and np.isfinite(rate).all()):raise ValueError('nonfinite routed components')
    if (flow<0).any() or (rate<0).any():raise ValueError('negative routed components')
    return flow,rate,status


def add_rule_predictions(frame):
    rules=fixed_flow_rules(frame)
    for rule in FLOW_RULES:
        for kind,rate in [('fixed_cvr',frame.stable_cvr),('model_cvr',frame.core_cvr)]:
            flow,cvr,status=route_components(frame,rules[rule],rate)
            frame[rule+'__'+kind]=flow*cvr
    flow,cvr,status=route_components(frame,frame.core_sessions,frame.core_cvr)
    frame['route_status']=status
    frame['learned_both_raw']=frame.core_sessions*frame.core_cvr
    frame['learned_both']=flow*cvr
    frame['direct_raw']=frame.core_direct
    frame['direct']=np.where(status=='sales_fallback',frame.baseline_last,
                              np.where(status=='zero_hold',0.,frame.direct_raw))
    frame['sales_last']=frame.baseline_last
    return frame


def selected_components(frame,method):
    rule,kind=method.split('__')
    rate=frame.stable_cvr if kind=='fixed_cvr' else frame.core_cvr
    return route_components(frame,fixed_flow_rules(frame)[rule],rate)
