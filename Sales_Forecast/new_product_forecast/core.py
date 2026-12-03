"""Pure monthly cohort functions; no source writes or external services."""
from pathlib import Path
import re
import numpy as np
import pandas as pd


def month_age(launch, month):
    if pd.isna(launch) or not str(launch).strip():
        return None
    return pd.Period(month, freq='M').ordinal-pd.Period(pd.Timestamp(launch),freq='M').ordinal


def lifecycle(launch, month):
    age=month_age(launch,month)
    return '年龄未知' if age is None else ('未上架' if age<0 else ('新品' if age<3 else '成熟产品'))


def canonical_products(products):
    p=products.copy()
    for name in ['统一编号','类目','上架日期']:
        if name not in p:p[name]=None
    for name in ['自定义sku','统一编号','类目']:
        p[name]=p[name].fillna('').astype(str).str.strip()
    p['研发款ID']=p['统一编号'].where(p['统一编号'].ne(''),p['自定义sku'])
    p['研发款口径']=np.where(p['统一编号'].ne(''),'源表统一编号','SKU代理（可能含变体）')
    prefix=p['自定义sku'].str.extract(r'^([A-Za-z]+)',expand=False).str.upper().fillna('无字母前缀')
    p['类目来源']=np.where(p['类目'].eq(''),'SKU前缀','源数据')
    p['类目']=p['类目'].where(p['类目'].ne(''),'前缀-'+prefix)
    # Only consolidate unambiguous spelling aliases; no inference from SKU when source category exists.
    p['类目']=p['类目'].replace({'玩具':'TY-玩具','派对':'PT-派对'})
    categories=p.groupby(['研发款ID','类目']).size().rename('n').reset_index().sort_values(['n','类目'],ascending=[False,True]).drop_duplicates('研发款ID')
    p=p.drop(columns='类目').merge(categories[['研发款ID','类目']],on='研发款ID',how='left',validate='many_to_one',sort=False)
    p['上架日期']=pd.to_datetime(p['上架日期'],errors='coerce')
    first=p.groupby('研发款ID')['上架日期'].min()
    p['首次上架日期']=p['研发款ID'].map(first)
    p['首次上架月']=p['首次上架日期'].dt.strftime('%Y-%m')
    p['上架日期来源']=np.where(p['上架日期'].notna(),'源记录',np.where(p['首次上架日期'].notna(),'同研发款其他记录','缺失'))
    return p


def allocate_integer(values):
    a=np.maximum(np.array(values,dtype=float),0)
    base=np.floor(a).astype(int)
    n=int(np.floor(a.sum()+0.5))-base.sum()
    order=np.argsort(-(a-base),kind='stable')
    base[order[:n]]+=1
    return base.tolist()


def launch_history(products, cutoff, start='2023-01'):
    p=products.drop_duplicates('研发款ID')
    p=p[p['首次上架月'].notna()&p['首次上架月'].le(cutoff)]
    idx=pd.MultiIndex.from_product([sorted(products['类目'].unique()),pd.period_range(start,cutoff,freq='M').astype(str)],names=['类目','上架月'])
    return p.groupby(['类目','首次上架月']).size().rename('款数').rename_axis(['类目','上架月']).reindex(idx,fill_value=0).reset_index()


def predict_launches(history, cutoff, targets, method='seasonal'):
    h=history[history['上架月'].le(cutoff)].copy()
    h['月']=h['上架月'].str[-2:].astype(int)
    end=pd.Period(cutoff,freq='M'); rows=[]
    for cat,g in h.groupby('类目',sort=True):
        last=g[g['上架月'].gt(str(end-12))]['款数'].sum()
        prev=g[g['上架月'].gt(str(end-24))&g['上架月'].le(str(end-12))]['款数'].sum()
        ratio=np.clip((last+12)/(prev+12),0.5,1.5)**0.5
        for target in targets:
            matches=g[g['月']==pd.Period(target,freq='M').month].sort_values('上架月',ascending=False).head(3)
            vals=matches['款数'].to_numpy(dtype=float)
            if len(vals)==0:pred=g.tail(12)['款数'].mean() if len(g) else 0.
            elif method=='seasonal':pred=vals[0]
            else:
                weights=np.array([1.,0.65,0.4])[:len(vals)]
                pred=float(np.average(vals,weights=weights))
                if method=='trend':pred*=ratio**min((pd.Period(target,freq='M')-end).n/12,1.5)
            rows.append({'类目':cat,'上架月':target,'预计款数':max(0.,pred),'数量模型':method})
    return pd.DataFrame(rows)


def curve_value(panel, cutoff, category, site, currency, age, season, mode='seasonal'):
    p=panel[(panel['年月']<=cutoff)&(panel['月龄']>=0)&(panel['月龄']<=24)&panel['站点'].eq(site)&panel['币种'].eq(currency)]
    cat=p[p['类目'].eq(category)]
    # Adjacent ages only used as a fallback when the exact-age cell has no observations.
    same=cat[cat['月龄'].eq(age)]
    if same.empty:same=cat[(cat['月龄']-age).abs().le(1)]
    seasonal=same[same['上市季节'].eq(season)]
    result={}
    for col,label in [('销量','销量'),('销售额','金额')]:
        pool=same[col].dropna()
        if len(pool)==0:
            pool=p[p['月龄'].eq(age)][col].dropna()
            if len(pool)==0:pool=p[(p['月龄']-age).abs().le(1)][col].dropna()
            source='跨类目同站点回退'
        else:source='同类目同站点同月龄'
        if len(pool)==0:
            mean=np.nan;n=0;std=np.nan
        else:
            mean=float(pool.mean());std=float(pool.std(ddof=0));n=len(pool)
            small=seasonal[col].dropna()
            if mode=='seasonal' and len(small):
                mean=float((small.sum()+8*mean)/(len(small)+8));source+='季节平滑'
        result['单款月销量' if col=='销量' else '单款月销售额']=max(mean,0.) if np.isfinite(mean) else np.nan
        result[label+'样本数']=n
        result[label+'样本标准差']=std
        result[label+'估计依据']=source if n else '无可用样本'
    return result


def create_version(path):
    Path(path).mkdir(parents=True,exist_ok=False)


def replace_actuals(forecast, actuals, keys):
    if forecast.duplicated(keys).any() or actuals.duplicated(keys).any():
        raise ValueError('Duplicate rolling keys')
    d=forecast.merge(actuals,on=keys,how='left',validate='one_to_one')
    d['有效值']=d['实际值'].where(d['实际值'].notna(),d['预测值'])
    d['值来源']=np.where(d['实际值'].notna(),'实际','预测（实际缺失）')
    return d


SITE_CURRENCIES={'US':'USD','UK':'GBP','DE':'EUR'}


def cohort_panel(products, monthly, cutoff, start='2024-01'):
    """One research design/site/month. Absent markets are structural zero; missing observed sales stay missing."""
    p=products.copy();k=['asin','自定义sku','站点']
    if p.duplicated(k).any():raise ValueError('Duplicate product keys')
    cols=k+['年月','销量','销售额']+(['销量缺失来源行数'] if '销量缺失来源行数' in monthly else [])
    calendar=pd.DataFrame({'年月':pd.period_range(start,cutoff,freq='M').astype(str)})
    expected=p[k+['研发款ID','上架日期','首次上架日期']].merge(calendar,how='cross')
    x=expected.merge(monthly[cols],on=k+['年月'],how='left',validate='one_to_one')
    if '销量缺失来源行数' in x:x.loc[x['销量缺失来源行数'].gt(0),'销量']=np.nan
    member_launch=x['上架日期'].fillna(x['首次上架日期']).dt.strftime('%Y-%m')
    not_yet=member_launch.notna()&x['年月'].lt(member_launch.fillna(''))
    x.loc[not_yet,['销量','销售额']]=0.
    x=x[x['年月'].le(cutoff)]
    groups=x.groupby(['研发款ID','站点','年月'])
    agg=groups[['销量','销售额']].sum(min_count=1)
    counts=groups[['销量','销售额']].count()
    sizes=groups.size()
    agg=agg.where(counts.eq(sizes,axis=0))
    aggdict={key:tuple(row) for key,row in zip(agg.index,agg.to_numpy())}
    records=[]
    for style,g in p.groupby('研发款ID'):
        first=g['首次上架日期'].iloc[0]
        if pd.isna(first):continue
        launch=str(pd.Period(first,freq='M'))
        if launch<start or launch>cutoff:continue
        category=g['类目'].iloc[0];season=(pd.Period(launch,freq='M').month-1)//3+1
        for site,currency in SITE_CURRENCIES.items():
            members=g[g['站点'].eq(site)]
            # Unknown site dates inherit first known design date; retained as a disclosed approximation.
            site_first=members['上架日期'].min()
            site_month=str(pd.Period(site_first,freq='M')) if pd.notna(site_first) else launch
            for month in pd.period_range(launch,cutoff,freq='M').astype(str):
                age=(pd.Period(month,freq='M')-pd.Period(launch,freq='M')).n
                if age>24:continue
                key=(style,site,month)
                structural=members.empty or month<site_month
                sales,amount=(0.,0.) if structural else aggdict.get(key,(np.nan,np.nan))
                records.append({'研发款ID':style,'类目':category,'站点':site,'币种':currency,'首次上架月':launch,'年月':month,'月龄':age,'上市季节':season,'销量':sales,'销售额':amount,'结构性未铺站':structural})
    return pd.DataFrame(records)


class CurveModel:
    def __init__(self,panel,cutoff,mode='seasonal'):
        self.mode=mode
        self.p=panel[(panel['年月']<=cutoff)&(panel['月龄'].between(0,24))]
        self.tables={}
        for col in ['销量','销售额']:
            for keys in [('类目','站点','币种','月龄'),('类目','站点','币种','月龄','上市季节'),('站点','币种','月龄')]:
                self.tables[(col,len(keys))]=self.p.groupby(list(keys))[col].agg(['count','sum','std'])

    def value(self,category,site,currency,age,season):
        result={}
        for col,label in [('销量','销量'),('销售额','金额')]:
            table=self.tables[(col,4)];key=(category,site,currency,age);source='同类目同站点同月龄'
            if key in table.index and table.loc[key,'count']>0:
                r=table.loc[key];n=int(r['count']);mean=r['sum']/n;std=r['std']
            else:
                candidates=[(category,site,currency,a) for a in [age-1,age+1] if (category,site,currency,a) in table.index]
                sub=table.loc[candidates] if candidates else table.iloc[:0]
                n=int(sub['count'].sum());mean=sub['sum'].sum()/n if n else np.nan;std=np.nan;source='同类目相邻月龄回退'
                if n==0:
                    broad=self.tables[(col,3)];bkey=(site,currency,age)
                    if bkey in broad.index and broad.loc[bkey,'count']>0:
                        r=broad.loc[bkey];n=int(r['count']);mean=r['sum']/n;std=r['std'];source='跨类目同站点回退'
            seasonal=self.tables[(col,5)];skey=key+(season,)
            if self.mode=='seasonal' and n and skey in seasonal.index:
                r=seasonal.loc[skey]
                if r['count']>0:mean=(r['sum']+8*mean)/(r['count']+8);source+='季节平滑'
            result['单款月销量' if col=='销量' else '单款月销售额']=max(float(mean),0.) if np.isfinite(mean) else np.nan
            result[label+'样本数']=n
            result[label+'估计依据']=source if n else '无可用样本'
            result[label+'样本标准差']=float(std) if pd.notna(std) else np.nan
        return result


def project_cohorts(plan,panel,cutoff,targets,mode='seasonal'):
    model=CurveModel(panel,cutoff,mode);rows=[];cache={}
    for r in plan.to_dict('records'):
        launch=pd.Period(r['上架月'],freq='M');season=(launch.month-1)//3+1
        for target in targets:
            age=(pd.Period(target,freq='M')-launch).n
            if age<0:continue
            for site,currency in SITE_CURRENCIES.items():
                key=(r['类目'],site,currency,age,season)
                if key not in cache:cache[key]=model.value(*key)
                est=cache[key]
                row={**r,'站点':site,'币种':currency,'目标年月':target,'月龄':age,'生命周期':'新品' if age<3 else '成熟产品',**est}
                row['预测销量']=r['预计款数']*est['单款月销量']
                row['预测销售额']=r['预计款数']*est['单款月销售额']
                rows.append(row)
    return pd.DataFrame(rows)


def round_launch_plan(plan):
    p=plan.copy();p['建议上线款数']=0
    for _,g in p.groupby(['类目',p['上架月'].str[:4]]):
        p.loc[g.index,'建议上线款数']=allocate_integer(g['预计款数'])
    return p
