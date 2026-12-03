"""Versioned, reproducible launch planning and lifecycle sales reporting."""
import argparse
import hashlib
import json
from datetime import datetime
from pathlib import Path
import numpy as np
import pandas as pd
from .core import (canonical_products,cohort_panel,launch_history,project_cohorts,
                   lifecycle,month_age,create_version,CurveModel,SITE_CURRENCIES)
from .models import count_models,curve_models

K=['asin','自定义sku','站点']

def save(d,path):d.to_csv(path,index=False,encoding='utf-8-sig')
def read(path):return pd.read_csv(path,dtype={k:str for k in K})
def sum_keep(s):return s.sum(min_count=1)

def lead_times(products,cutoff):
    p=products.copy();p['开发日期']=pd.to_datetime(p['开发日期'],errors='coerce')
    g=p.groupby('研发款ID').agg(类目=('类目','first'),首次上架日期=('首次上架日期','first'),开发日期=('开发日期','min'))
    g=g[g['首次上架日期'].notna()&g['首次上架日期'].le(pd.Period(cutoff,freq='M').end_time)]
    g['开发至上架天数']=(g['首次上架日期']-g['开发日期']).dt.days
    valid=g[g['开发至上架天数'].ge(0)]
    summary=valid.groupby('类目')['开发至上架天数'].agg(有效款数='count',开发周期中位天数='median',开发周期P80天数=lambda s:s.quantile(.8)).reset_index()
    return summary,g.reset_index()


def known_product_projection(products,monthly,base,targets,sales_cutoff,launch_cutoff,panel,mode):
    """Original product forecasts retained initially; later actuals calibrate the old baseline.
    Newly observed products absent from the original forecast use observed pace, not a duplicate synthetic cohort.
    """
    meta=products[K+['类目','研发款ID','首次上架日期','首次上架月','币种','上架日期']].copy().rename(columns={'上架日期':'产品上架日期'})
    base=base[base['目标年月'].isin(targets)].copy()
    base=base.drop(columns=[c for c in ['类目','研发款ID','首次上架日期','首次上架月','币种'] if c in base])
    base=base.merge(meta,on=K,how='inner',validate='many_to_one')
    # Local historical price; no cross-currency fill.
    past=monthly[monthly['年月'].le(sales_cutoff)].copy()
    price=past[past['销量'].gt(0)&past['销售额'].gt(0)].sort_values('年月').drop_duplicates(K,keep='last').copy()
    price['计价单价']=price['销售额']/price['销量'];price=price[K+['计价单价']]
    if '预测销售额' not in base:base['预测销售额']=np.nan
    base=base.drop(columns=[c for c in ['计价单价'] if c in base]).merge(price,on=K,how='left',validate='many_to_one')
    if '预测月销量' in base:base=base.rename(columns={'预测月销量':'预测销量'})
    base['预测销售额']=base['预测销量']*base['计价单价']
    base['来源']='已有产品原模型预测'
    # Calibration consumes only observed months that the supplied baseline predicted.
    recent_start=str(pd.Period(sales_cutoff,freq='M')-2)
    calibration=monthly[monthly['年月'].between(recent_start,sales_cutoff)][K+['年月','销量']].merge(
      # baseline includes bridge months for rolling adjustment
      known_product_projection.full_baseline[K+['目标年月','预测月销量']].rename(columns={'目标年月':'年月','预测月销量':'原预测销量'}),on=K+['年月'],how='inner',validate='one_to_one')
    calibration=calibration[calibration['销量'].notna()&calibration['原预测销量'].gt(0)]
    if len(calibration):
        cal=calibration.groupby(K).agg(实际销量=('销量','sum'),原预测销量=('原预测销量','sum'),有效月数=('年月','nunique')).reset_index()
        # Three prior-equivalent months shrink unstable single-month corrections toward the baseline.
        cal['校准系数']=(cal['实际销量']+3*cal['原预测销量']/cal['有效月数'])/(cal['原预测销量']+3*cal['原预测销量']/cal['有效月数'])
        base=base.merge(cal[K+['校准系数']],on=K,how='left',validate='many_to_one');base['校准系数']=base['校准系数'].fillna(1.)
        base['预测销量']*=base['校准系数'];base['预测销售额']*=base['校准系数']
        base.loc[base['校准系数'].ne(1),'来源']='已有产品原预测按最近实际校准'
    rows=[];existing_keys=set(map(tuple,base[K].drop_duplicates().to_numpy()));model=CurveModel(panel,sales_cutoff,mode)
    for r in meta.to_dict('records'):
        if tuple(r[k] for k in K) in existing_keys:continue
        if pd.notna(r['首次上架月']) and r['首次上架月']>launch_cutoff:continue
        hist=past.copy() if past.empty else past
        mask=np.ones(len(hist),dtype=bool)
        for key in K:mask&=hist[key].eq(r[key]).to_numpy()
        hist=hist.loc[mask].sort_values('年月')
        individual=r['产品上架日期'] if pd.notna(r['产品上架日期']) else r['首次上架日期']
        if pd.notna(individual):hist=hist[hist['年月'].ge(str(pd.Period(individual,freq='M')))]
        hist=hist.tail(3)
        q=hist['销量'].mean();a=hist['销售额'].mean()
        # Missing source launch or no measurable pace is explicitly left unestimated.
        for target in targets:
            age=month_age(r['首次上架日期'],target)
            if age is not None and age<0:continue
            rows.append({**r,'目标年月':target,'预测销量':q,'预测销售额':a,'来源':'原模型未覆盖产品最近三月均值（待验证）'})
    if rows:
        extra=pd.DataFrame(rows)
        base=extra if base.empty else pd.concat([base,extra],ignore_index=True)
    # Real observations replace forecasts only where nonmissing, independently for units and amounts.
    actual=monthly[monthly['年月'].isin(targets)].rename(columns={'年月':'目标年月','销量':'实际销量','销售额':'实际销售额'})
    base=base.merge(actual[K+['目标年月','实际销量','实际销售额']],on=K+['目标年月'],how='left',validate='one_to_one')
    happened=base['目标年月'].le(sales_cutoff)
    base['销量值来源']=np.where(happened&base['实际销量'].notna(),'实际',np.where(happened,'预测（实际缺失）',base['来源']))
    base['金额值来源']=np.where(happened&base['实际销售额'].notna(),'实际',np.where(happened,'预测（实际缺失）',base['来源']))
    base.loc[happened&base['实际销量'].notna(),'预测销量']=base.loc[happened&base['实际销量'].notna(),'实际销量']
    base.loc[happened&base['实际销售额'].notna(),'预测销售额']=base.loc[happened&base['实际销售额'].notna(),'实际销售额']
    base['生命周期']=[lifecycle(a,b) for a,b in zip(base['首次上架日期'],base['目标年月'])]
    base=base[base['生命周期'].ne('未上架')]
    base['批次来源']='已知产品'
    return base


def strict_summaries(detail):
    keys=['类目','站点','币种','目标年月','生命周期','批次来源']
    g=detail.groupby(keys,dropna=False)
    r=g[['预测销量','预测销售额']].sum(min_count=1).reset_index()
    missing=g.agg(销量未估计明细数=('预测销量',lambda s:int(s.isna().sum())),金额未估计明细数=('预测销售额',lambda s:int(s.isna().sum()))).reset_index()
    return r.merge(missing,on=keys,validate='one_to_one')



def target_year_cohorts(known, projected, year):
    observed=known[known['首次上架月'].fillna('').str[:4].eq(str(year))].copy()
    observed['上架月']=observed['首次上架月']
    observed['月龄']=[month_age(a,b) for a,b in zip(observed['首次上架日期'],observed['目标年月'])]
    observed['批次来源']='目标年已上新'
    future=projected[projected['上架月'].str[:4].eq(str(year))].copy()
    return pd.concat([observed,future],ignore_index=True)


def run(args):
    root=Path(args.root);out=Path(args.output);create_version(out)
    cache=root/'outputs/new_product_forecast_cache'
    if args.products:
        products=canonical_products(read(args.products))
    else:products=pd.read_pickle(cache/'products.pkl')
    monthly=read(args.monthly) if args.monthly else pd.read_pickle(cache/'monthly.pkl')
    if monthly.duplicated(K+['年月']).any():raise ValueError('Duplicate actual product-month keys')
    if products.duplicated(K).any():raise ValueError('Duplicate product keys')
    cutoff=args.launch_through;sales=args.sales_through
    if sales>cutoff:raise ValueError('Sales cutoff cannot exceed launch metadata cutoff')
    if monthly['年月'].max()<sales:raise ValueError('Sales cutoff exceeds available actual data')
    if args.products is None and cutoff>'2026-09':raise ValueError('Updated launch cutoff requires updated --products CSV, not the frozen snapshot')
    if args.monthly is None and sales>'2026-08':raise ValueError('Updated reliable sales cutoff requires updated --monthly CSV; September snapshot is incomplete')
    products=products.copy();products['开发日期']=pd.to_datetime(products.get('开发日期'),errors='coerce')
    # Future dated rows must not be counted as observed launches or known forecast products.
    products=products[products['首次上架月'].isna()|products['首次上架月'].le(cutoff)]
    end=f'{args.year}-12';future_start=str(pd.Period(cutoff,freq='M')+1)
    targets=pd.period_range(f'{args.year}-01',end,freq='M').astype(str).tolist()
    future_months=pd.period_range(future_start,end,freq='M').astype(str).tolist()
    if not future_months:raise ValueError('Target year must include months after metadata cutoff')
    history=launch_history(products,cutoff)
    panel=cohort_panel(products,monthly,sales)
    print(f'cohort panel rows={len(panel)}',flush=True)
    plan,countbt,selection,counthold=count_models(history,cutoff,future_months)
    mode,curvebt,curvescores,curvehold,factors=curve_models(panel,sales)
    print(f'selected curve={mode}',flush=True)
    lead,lead_detail=lead_times(products,cutoff)
    plan=plan.merge(lead,on='类目',how='left',validate='many_to_one')
    plan['建议启动开发月份']=[str(pd.Period(m,freq='M').start_time-pd.Timedelta(days=float(days)))[:7] if pd.notna(days) and n>=10 else '' for m,days,n in zip(plan['上架月'],plan['开发周期中位天数'],plan['有效款数'])]
    plan['开发周期依据']=np.where(plan['有效款数'].ge(10),'历史开发日期到首次上架日期中位数','有效样本不足，启动时间未估计')
    plan['计划状态']=np.where(plan['上架月'].lt(args.run_date[:7]),'历史桥接预测，待补实际',np.where(plan['上架月'].eq(args.run_date[:7]),'本月预测，待补实际','未来预测'))
    plan['启动状态']=np.where(plan['建议启动开发月份'].eq(''),'开发周期待核实',np.where(plan['建议启动开发月份'].lt(args.run_date[:7]),'建议启动月已过，需核实在研项目','按历史开发周期倒排'))
    plan.loc[plan['预计款数'].eq(0),'建议启动开发月份']=''
    plan.loc[plan['预计款数'].eq(0),'启动状态']='基准无上新安排'
    plan['上新口径']='研发款首次上架；款数为源表统一编号代理，非立项数'
    projections=project_cohorts(plan,panel,sales,targets,mode)
    projections['批次来源']=np.where(projections['上架月'].str[:4].eq(str(args.year)),'目标年预计上新','跨年桥接预计上新')
    projections['保守销售额']=projections['单款月销售额']*projections['保守款数']
    projections['积极销售额']=projections['单款月销售额']*projections['积极款数']
    for site,(low,high) in factors.items():
        mask=projections['站点'].eq(site);projections.loc[mask,'保守销售额']*=low;projections.loc[mask,'积极销售额']*=high
    zero=projections['预计款数'].eq(0)
    projections.loc[zero,['预测销量','预测销售额']]=0.
    projections.loc[projections['保守款数'].eq(0),'保守销售额']=0.
    projections.loc[projections['积极款数'].eq(0),'积极销售额']=0.
    base=read(args.existing_forecast) if args.existing_forecast else read(root/'outputs/recursive_forecast_15m_model20261103_origin202609/predictions.csv')
    known_product_projection.full_baseline=base.copy()
    known=known_product_projection(products,monthly,base,targets,sales,cutoff,panel,mode)
    # Every synthetic launch is strictly after the known-launch cutoff, so the two universes are disjoint.
    assert (projections['上架月']>cutoff).all()
    detail=pd.concat([known,projections],ignore_index=True)
    summary=strict_summaries(detail)
    annual=summary.groupby(['类目','站点','币种','生命周期','批次来源'],dropna=False)[['预测销量','预测销售额']].sum(min_count=1).reset_index()
    # Sales attributable to target-year cohorts, split by lifecycle in the year.
    newyear=target_year_cohorts(known,projections,args.year)
    cohort_revenue=newyear.groupby(['类目','上架月','站点','币种'])[['预测销量','预测销售额','保守销售额','积极销售额']].sum(min_count=1).reset_index()
    first90=newyear[newyear['月龄'].lt(3)].groupby(['类目','上架月','站点','币种'])[['预测销量','预测销售额']].sum(min_count=1).reset_index().rename(columns={'预测销售额':'年内新品阶段销售额','预测销量':'年内新品阶段销量'})
    cohort_revenue=cohort_revenue.merge(first90,on=['类目','上架月','站点','币种'],how='left',validate='one_to_one')
    # Full first-three-month revenue can extend beyond December; show separately, never add to year totals.
    curve=CurveModel(panel,sales,mode);ninety=[]
    for r in plan[plan['上架月'].str[:4].eq(str(args.year))].to_dict('records'):
        season=(pd.Period(r['上架月'],freq='M').month-1)//3+1
        for site,currency in SITE_CURRENCIES.items():
            e=[curve.value(r['类目'],site,currency,age,season) for age in range(3)]
            vals=[x['单款月销售额'] for x in e]
            ninety.append({'类目':r['类目'],'上架月':r['上架月'],'站点':site,'币种':currency,'完整前三月预计销售额':sum(vals)*r['预计款数'] if all(pd.notna(v) for v in vals) else np.nan,'前三月金额最小样本数':min(x['金额样本数'] for x in e)})
    known90=[]
    observed_year=newyear[newyear['批次来源'].eq('目标年已上新')]
    for keys,g in observed_year.groupby(['类目','上架月','站点','币种']):
        early=g[g['月龄'].between(0,2)]
        amount=early['预测销售额'].sum() if early['目标年月'].nunique()==3 and early['预测销售额'].notna().all() else np.nan
        item=dict(zip(['类目','上架月','站点','币种'],keys));item.update({'完整前三月预计销售额':amount,'前三月金额最小样本数':np.nan});known90.append(item)
    ninety.extend(known90)
    cohort_revenue=cohort_revenue.merge(pd.DataFrame(ninety),on=['类目','上架月','站点','币种'],how='left',validate='one_to_one')
    observed_counts=history[history['上架月'].str[:4].eq(str(args.year))&history['上架月'].le(cutoff)].copy()
    if len(observed_counts):
        observed_counts['预计款数']=observed_counts['款数'];observed_counts['建议上线款数']=observed_counts['款数']
        observed_counts['保守款数']=observed_counts['款数'];observed_counts['积极款数']=observed_counts['款数']
        observed_counts['数量模型']='实际已上新';observed_counts['计划状态']='实际已上新'
        plan=pd.concat([observed_counts.drop(columns='款数'),plan],ignore_index=True).sort_values(['类目','上架月'])
    currency_totals=summary.groupby(['站点','币种','目标年月'])[['预测销量','预测销售额']].sum(min_count=1).reset_index()
    for col in ['预测销量','预测销售额']:
        assert np.isclose(summary[col].sum(),detail[col].sum(),rtol=1e-10)
        assert np.isclose(annual[col].sum(),detail[col].sum(),rtol=1e-10)
    files={'上新计划':plan,'历史上新款数':history,'研发款产品映射':products,'开发周期样本':lead_detail,'开发周期汇总':lead,
      '上新数量回测':countbt,'数量模型选择':selection,'数量最终留出验证':counthold,'新品销售曲线回测':curvebt,'销售模型选择':curvescores,'销售最终留出验证':curvehold,
      '预计上新批次月度贡献':projections,'已知产品月度预测':known,'类目站点生命周期月度汇总':summary,'类目站点生命周期全年汇总':annual,
      '站点月度总销售预测':currency_totals,'2027上新批次销售额':cohort_revenue}
    if args.previous:
        prev=Path(args.previous)
        prior=read(prev/'类目站点生命周期月度汇总.csv')
        keys=['类目','站点','币种','目标年月','生命周期','批次来源']
        diff=summary.merge(prior[keys+['预测销量','预测销售额']],on=keys,how='outer',suffixes=('_本版','_前版'),indicator=True,validate='one_to_one')
        diff['记录变化']=diff['_merge'].astype(str)
        for col in ['预测销量','预测销售额']:
            # A missing key is an added/removed forecast; a missing value in a present key remains missing.
            left=diff[col+'_本版'].where(diff['_merge']!='right_only',0)
            right=diff[col+'_前版'].where(diff['_merge']!='left_only',0)
            diff[col+'调整额']=left-right
        files['与前版预测差异']=diff.drop(columns='_merge')
        priorplan=read(prev/'上新计划.csv');keys=['类目','上架月']
        files['与前版上新计划差异']=plan[keys+['预计款数','建议上线款数']].merge(priorplan[keys+['预计款数','建议上线款数']],on=keys,how='outer',suffixes=('_本版','_前版'),validate='one_to_one')
    else:
        files['与前版预测差异']=pd.DataFrame(columns=['说明']);files['与前版上新计划差异']=pd.DataFrame(columns=['说明'])
    for name,frame in files.items():save(frame,out/(name+'.csv'))
    coverage=monthly[monthly['年月'].le(sales)].groupby('年月').agg(有效销量产品数=('销量','count'),有效金额产品数=('销售额','count')).reset_index()
    save(coverage,out/'实际数据覆盖.csv')
    # A compact, machine-readable report powers the Excel builder; no invented zero for missing values.
    payload={name:json.loads(df.to_json(orient='split',date_format='iso',force_ascii=False)) for name,df in files.items() if name not in ['已知产品月度预测','研发款产品映射','预计上新批次月度贡献','开发周期样本']}
    audit=json.loads((cache/'source_audit.json').read_text(encoding='utf-8')) if not args.products else {'updated_products_source':args.products}
    manifest={'run_date':args.run_date,'launch_through':cutoff,'sales_through':sales,'target_year':args.year,'curve_model':mode,'previous':args.previous,'source_audit':audit,
      'known_product_rows':len(known),'planned_cohort_rows':len(projections),'known_designs':int(products['研发款ID'].nunique()),
      'year_launch_recommendation':int(plan.loc[plan['上架月'].str[:4].eq(str(args.year)),'建议上线款数'].sum()),
      'year_launch_expected':float(plan.loc[plan['上架月'].str[:4].eq(str(args.year)),'预计款数'].sum()),
      'verified_lifecycle_partition':True,'verified_summary_reconciliation':True,'verified_future_cohorts_after_cutoff':True,
      'unit_missing_known_rows':int(known['预测销量'].isna().sum()),'amount_missing_known_rows':int(known['预测销售额'].isna().sum()),
      'source_hashes':{str(p):hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in [args.products or cache/'products.pkl',args.monthly or cache/'monthly.pkl',args.existing_forecast or root/'outputs/recursive_forecast_15m_model20261103_origin202609/predictions.csv']}}
    (out/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    (out/'report_data.json').write_text(json.dumps({'manifest':manifest,'tables':payload},ensure_ascii=False,allow_nan=False),encoding='utf-8')
    notes=f'''# 新品滚动预测口径与使用说明
本版运行日期：{args.run_date}。上架信息截至{cutoff}，可靠销售截至{sales}。报告年度：{args.year}。
## 新品与成熟
按研发款全球首次上架月计算月龄；当月及随后两个月为新品，第4个月起为成熟产品。月度数据是90天近似，不是逐日划分。日期缺失单列年龄未知，不强行归类。跨站铺货不重计研发款。
## 上新与开发
源表统一编号优先，SKU回退；统一编号可能未完全归并变体，款数仍为研发款代理。历史自然上新预测不等于产能承诺或最优投入。缺上架日期的研发款不进入上新数量和年龄曲线，未按缺失比例外推。没有历史立项、取消数据，不推算立项数。开发时间由有日期的同类目研发款历史中位数倒排，少于10款不填；日期定义需研发复核，过去的建议启动月份提示核实在研项目。
## 数量模型
候选为最近同月、近三次同月加权、加权加阻尼趋势。历史零上新月份保留。按类目用较早滚动回测选择，最后一个季度单独留出。训练计数起点为2023-01。保守积极数量范围来自模型选择期月绝对误差P80，属于经验情景，不承诺80%概率。整数上线建议按类目和年度最大余数分配，销售额用连续预期款数计算。
## 销售曲线
用2024年以来可识别首次上架的研发款，按站点、本位币、月龄建立平均销售曲线，含0销量和失败款。不存在或尚未铺货的站点作为结构性0；已有产品的空销量、空金额不作0；同研发款同站点任一成员金额或销量缺失则该指标该月不参与曲线。上市季度效果向同类目全季度平滑8个样本，样本不足回退并在批次明细显示样本数。选择曲线按各站点WAPE平均，不把不同币种加总评估。只做前三月曲线留出验证，较长月龄和全年产出仍有额外不确定性。销售额直接使用历史同币种单款实现金额均值，不用只有成功订单的均价排除失败款。
## 销售额组成
已知产品使用原模型预测销量，金额按可靠销售截止月以前的最近有效成交均价重估，按研发款年龄划分；原模型未覆盖产品单列最近三月均值估计。未来上新从上架截止后的第一个月开始，含跨年桥接批次，超过三个月自动进入成熟项；目标年上新批次的年内总贡献也包含其成熟后的贡献。完整前三月金额可跨到下一年，不与当年金额重复相加。USD、GBP、EUR不直接相加。DE沿用旧模型将欧洲其他国家归并的口径，不代表纯德国。
## 滚动更新
每次传入更新后的产品映射、实际月表、截止月和全新输出目录；可传入重新生成的存量预测。已发生且实际非空的产品月份替换预测；缺失保留预测并标明。未提供新存量预测时，已有产品原预测按最近三个月实际与原预测的比值校准，向原预测收缩3个月；新增已知产品按上架后最近三个月均值估计，未产生任何上架后观测时留空，均明确标记。将截止后的旧虚拟批次删除，改为实际新上架产品；只预测新截止后仍未发生的上新。--previous输出前后两版同月份差异。旧目录不覆写，重复版本报错；不自动定时运行。统计月份以参数为准，不以电脑日期猜数据已完整。
## 重要限制
仅有当前源表快照，历史已下架产品可能缺失，且上架日期、类目可能事后回填，回测不是当年真实部署盲测。记录缺失不是随机，因此结果是可识别产品样本上的规划基准。2026-09销售明显不完整，本版不用其校准曲线。未建模研发产能、预算、补货、库存消耗或新品对老品的蚕食，总销售额为可计价部分，空金额数单列。回测表现较差时应按季度小批验证调整，不能直接视为硬性开发指标。
'''
    (out/'使用说明.md').write_text(notes,encoding='utf-8')
    print(json.dumps(manifest,ensure_ascii=False),flush=True)
    return out


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',default='.');p.add_argument('--output',required=True)
    p.add_argument('--launch-through',default='2026-09');p.add_argument('--sales-through',default='2026-08')
    p.add_argument('--year',type=int,default=2027);p.add_argument('--run-date',default='2026-11-17')
    p.add_argument('--products');p.add_argument('--monthly');p.add_argument('--existing-forecast');p.add_argument('--previous')
    run(p.parse_args())
if __name__=='__main__':main()
