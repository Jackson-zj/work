"""Chronological model selection and empirical scenario ranges."""
import numpy as np
import pandas as pd
from .core import predict_launches, CurveModel, allocate_integer, round_launch_plan


def count_models(history, cutoff, targets):
    methods=['seasonal','weighted','trend'];folds=[]
    # Final available quarter is held out of model selection.
    end=pd.Period(cutoff,freq='M')
    origins=list(pd.period_range('2024-12',end-3,freq='M'))[::3]
    if not origins:raise ValueError('At least 2024-12 through a 3-month validation window required')
    for origin in origins:
        months=[str(origin+i) for i in range(1,4) if origin+i<=end]
        actual=history[history['上架月'].isin(months)]
        for method in methods:
            pred=predict_launches(history,str(origin),months,method).merge(actual,on=['类目','上架月'],validate='one_to_one')
            pred['回测起点']=str(origin);pred['回测用途']='最终留出' if origin==origins[-1] else '模型选择'
            pred['绝对误差']=(pred['预计款数']-pred['款数']).abs();folds.append(pred)
    bt=pd.concat(folds,ignore_index=True)
    tune=bt[bt['回测用途']=='模型选择']
    if tune.empty:tune=bt
    scores=tune.groupby(['类目','数量模型']).agg(绝对误差=('绝对误差','sum'),实际款数=('款数','sum')).reset_index()
    scores['WAPE']=scores['绝对误差']/scores['实际款数'].replace(0,np.nan)
    # Deterministic tie break prefers seasonal, then fewer moving parts.
    rank={m:i for i,m in enumerate(methods)};scores['复杂度']=scores['数量模型'].map(rank)
    selected=scores.sort_values(['WAPE','复杂度'],na_position='last').drop_duplicates('类目')
    chunks=[]
    for r in selected.to_dict('records'):
        cat=r['类目'];method=r['数量模型']
        pred=predict_launches(history[history['类目']==cat],cutoff,targets,method)
        residual=tune[(tune['类目']==cat)&(tune['数量模型']==method)]['绝对误差']
        radius=float(residual.quantile(.8)) if len(residual) else 0.
        pred['保守款数']=(pred['预计款数']-radius).clip(lower=0);pred['积极款数']=pred['预计款数']+radius
        pred['回测月绝对误差P80']=radius;pred['数量回测WAPE']=r['WAPE'];chunks.append(pred)
    plan=pd.concat(chunks,ignore_index=True)
    plan=round_launch_plan(plan)
    chosen=bt.merge(selected[['类目','数量模型']],on=['类目','数量模型'],how='inner')
    hold=chosen[chosen['回测用途']=='最终留出']
    return plan,bt,selected.drop(columns='复杂度'),hold


def curve_models(panel, cutoff):
    modes=['pooled','seasonal'];rows=[]
    end=pd.Period(cutoff,freq='M')
    # Each new cohort's first three calendar months are evaluated, with no future sales in training.
    origins=list(pd.period_range('2024-09',end-5,freq='M'))[::3]
    for origin in origins:
        test=panel[(panel['首次上架月']>str(origin))&(panel['首次上架月']<=str(origin+3))&panel['月龄'].between(0,2)&(panel['年月']<=cutoff)]
        if test.empty:continue
        for mode in modes:
            model=CurveModel(panel,str(origin),mode);cache={};out=test.copy()
            predq=[];preda=[]
            for r in out.to_dict('records'):
                key=(r['类目'],r['站点'],r['币种'],r['月龄'],r['上市季节'])
                if key not in cache:cache[key]=model.value(*key)
                predq.append(cache[key]['单款月销量']);preda.append(cache[key]['单款月销售额'])
            out['预测销量']=predq;out['预测销售额']=preda
            for keys,g in out.groupby(['类目','站点','币种']):
                q=g[g['销量'].notna()&g['预测销量'].notna()];a=g[g['销售额'].notna()&g['预测销售额'].notna()]
                rows.append({'回测起点':str(origin),'回测用途':'最终留出' if origin==origins[-1] else '模型选择','曲线模型':mode,'类目':keys[0],'站点':keys[1],'币种':keys[2],
                  '实际销量':q['销量'].sum(),'预测销量':q['预测销量'].sum(),'销量有效产品月':len(q),'实际销售额':a['销售额'].sum(),'预测销售额':a['预测销售额'].sum(),'金额有效产品月':len(a),'产品月数':len(g),
                  '销量绝对误差':abs(q['预测销量'].sum()-q['销量'].sum()),'金额绝对误差':abs(a['预测销售额'].sum()-a['销售额'].sum())})
    bt=pd.DataFrame(rows)
    if bt.empty:raise ValueError('No dated launch cohorts available for chronological sales validation')
    tune=bt[bt['回测用途']=='模型选择']
    if tune.empty:tune=bt
    scores=tune.groupby(['曲线模型','站点','币种'])[['金额绝对误差','实际销售额']].sum().reset_index()
    scores['WAPE']=scores['金额绝对误差']/scores['实际销售额'].replace(0,np.nan)
    best=scores.groupby('曲线模型')['WAPE'].mean().sort_values(kind='stable').index[0]
    selected=bt[bt['曲线模型']==best].copy()
    selected['销量WAPE分子']=selected['销量绝对误差'];selected['金额WAPE分子']=selected['金额绝对误差']
    factors={}
    for site,g in tune[tune['曲线模型']==best].groupby('站点'):
        ratios=g.loc[g['预测销售额'].gt(0),'实际销售额']/g.loc[g['预测销售额'].gt(0),'预测销售额']
        factors[site]=(min(1.,max(0.,float(ratios.quantile(.2)))) if len(ratios) else 0.,max(1.,float(ratios.quantile(.8))) if len(ratios) else 2.)
    return best,bt,scores,selected[selected['回测用途']=='最终留出'],factors
