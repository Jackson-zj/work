from pathlib import Path
import hashlib
import inspect
import json
import warnings
import numpy as np
import pandas as pd

NUMERIC = {
    'units':'销量','orders':'订单量','sessions':'Sessions-Total','export_cvr':'CVR',
    'price':'平均销售价格','ad_clicks':'广告点击量','ad_impressions':'广告曝光量',
    'ad_cost_raw':'广告花费','ad_orders':'广告订单量','buybox':'BuyBox',
    'rating':'星级/评分','reviews':'评论数','refunds':'退款量',
}


def clean_source(raw: pd.DataFrame):
    d=pd.DataFrame(index=raw.index)
    for name,col in [('shop','店铺/站点'),('asin','ASIN'),('msku','MSKU'),('sku','SKU'),('category','品类')]:
        d[name]=raw[col].astype('string').str.strip() if col in raw else pd.Series(pd.NA,index=raw.index,dtype='string')
    d['month']=pd.to_datetime(raw['日期'].astype(str).str[:10],errors='coerce')
    if d.month.isna().any():
        raise ValueError('invalid month in source')
    if not d.month.dt.is_month_start.all():
        raise ValueError('source must contain calendar-month periods')
    for name,col in NUMERIC.items():
        d[name]=pd.to_numeric(raw[col],errors='coerce') if col in raw else np.nan
    d['source_file']=raw['_source_file'].astype('string') if '_source_file' in raw else 'fixture'
    invalid=d.asin.isna()|d.asin.isin(['','-'])|d.shop.isna()|d.shop.isin(['','-'])
    quality={'source_rows':len(d),'invalid_key_rows':int(invalid.sum()),
             'invalid_key_units':float(d.loc[invalid,'units'].sum())}
    d=d.loc[~invalid].copy()
    if d.duplicated(['shop','asin','month']).any():
        raise ValueError('duplicate valid shop/ASIN/month; resolve MSKU/session ownership before training')
    for c in ['units','orders','sessions']:
        quality['negative_'+c]=int(d[c].lt(0).sum())
        d.loc[d[c].lt(0),c]=np.nan
    d['days']=d.month.dt.days_in_month.astype(float)
    d['site']=d.shop.str.rsplit(':',n=1).str[-1]
    d['unit_cvr']=d.units/d.sessions.where(d.sessions.gt(0))
    d['ad_cost']=(-d.ad_cost_raw).where(d.ad_cost_raw.le(0))
    d.loc[d.price.le(0),'price']=np.nan
    quality.update({'valid_rows':len(d),'missing_sessions':int(d.sessions.isna().sum()),
        'missing_sessions_positive_units':int((d.sessions.isna()&d.units.gt(0)).sum()),
        'zero_sessions_positive_units':int((d.sessions.eq(0)&d.units.gt(0)).sum()),
        'unit_cvr_above_one':int(d.unit_cvr.gt(1).sum()),
        'positive_ad_cost_raw':int(d.ad_cost_raw.gt(0).sum()),
        'first_month':str(d.month.min().date()),'last_month':str(d.month.max().date())})
    return d.sort_values(['shop','asin','month']).reset_index(drop=True),quality


def cleaning_signature():
    content=inspect.getsource(clean_source)+json.dumps(NUMERIC,sort_keys=True)+pd.__version__
    return hashlib.sha256(content.encode('utf-8')).hexdigest()


def load_source(root: Path, output: Path):
    paths=sorted(p for p in (root/'data').glob('*.xlsx') if not p.name.startswith('~$'))
    if not paths:
        raise FileNotFoundError('No source xlsx files')
    manifest=[{'file':p.name,'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in paths]
    output.mkdir(parents=True,exist_ok=True)
    mp=output/'source_manifest.json';cache=output/'monthly.parquet';qp=output/'quality.json'
    cp=output/'cleaning_cache.json'
    signature=cleaning_signature()
    if (mp.exists() and cache.exists() and qp.exists() and cp.exists()
        and json.loads(cp.read_text(encoding='utf-8')).get('signature')==signature
        and json.loads(mp.read_text(encoding='utf-8'))==manifest):
        return pd.read_parquet(cache),json.loads(qp.read_text(encoding='utf-8')),manifest
    frames=[]
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore',message='Workbook contains no default style')
        for path in paths:
            frame=pd.read_excel(path); frame['_source_file']=path.name; frames.append(frame)
            print('SOURCE',path.name,len(frame),flush=True)
    d,quality=clean_source(pd.concat(frames,ignore_index=True))
    d.to_parquet(cache,index=False)
    mp.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    qp.write_text(json.dumps(quality,ensure_ascii=False,indent=2),encoding='utf-8')
    cp.write_text(json.dumps({'signature':signature}),encoding='utf-8')
    return d,quality,manifest
