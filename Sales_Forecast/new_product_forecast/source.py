"""Read source XML without Excel recalculation; preserve all legacy aggregation rules."""
import json
import re
import zipfile
from pathlib import Path
from collections import Counter
import pandas as pd
from lxml import etree as ET
from build_training_dataset import parse_launch, resolve_site
from .core import canonical_products
NS='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
K=['asin','自定义sku','站点']


def read_metadata(workbook, quality, skipped):
    recover=set(skipped.loc[skipped['跳过原因'].eq('产品类目缺失'),'源表行号'].astype(int))
    cols=quality['columns'];reverse={ref:(kind,month) for kind in ['sales','amounts'] for month,ref in cols[kind].items()}
    metadata=[];recovered=[]
    with zipfile.ZipFile(workbook) as z:
        strings=[]
        if 'xl/sharedStrings.xml' in z.namelist():
            for _,e in ET.iterparse(z.open('xl/sharedStrings.xml'),events=('end',),tag=NS+'si'):
                strings.append(''.join(e.itertext()));e.clear()
        for _,row in ET.iterparse(z.open('xl/worksheets/sheet1.xml'),events=('end',),tag=NS+'row'):
            number=int(row.attrib['r'])
            if number<3:
                row.clear();continue
            vals={};extra={}
            for c in row:
                ref=re.sub(r'\d','',c.attrib.get('r',''))
                if ref not in ['C','D','E','J','K','L','M','N'] and not (number in recover and ref in reverse):continue
                v=c.find(NS+'v');value=v.text if v is not None else None
                if c.attrib.get('t')=='s':value=strings[int(value)] if value is not None else None
                elif c.attrib.get('t')=='inlineStr':value=''.join(c.itertext())
                elif c.attrib.get('t')=='e':value=None
                elif value is not None:
                    try:value=float(value)
                    except ValueError:pass
                if ref in reverse:extra[reverse[ref]]=value
                else:vals[ref]=value
            if vals:
                def clean(x):return '' if x is None else str(x).strip()
                code=clean(vals.get('N'))
                if code in ['0','0.0','-','/','无','nan']:code=''
                metadata.append({'源表行号':number,'统一编号':code,'开发日期':parse_launch(vals.get('D'))})
                if number in recover:
                    asin=clean(vals.get('L')).upper();sku=clean(vals.get('M'));currency=clean(vals.get('K')).upper();site,_=resolve_site(vals.get('J'),currency)
                    launch=parse_launch(vals.get('C'))
                    for month in sorted(cols['sales']):
                        def value(kind):
                            x=extra.get((kind,month));return x if isinstance(x,(int,float)) else None
                        recovered.append({'asin':asin,'自定义sku':sku,'站点':site,'类目':None,'币种':currency,'年月':month,'销量':value('sales'),'销售额':value('amounts'),'上架日期':launch,'源表行号':number})
            row.clear()
            while row.getprevious() is not None:del row.getparent()[0]
    return pd.DataFrame(metadata),pd.DataFrame(recovered)


def load_data(root,cache):
    root=Path(root);source=root/'outputs/sales_training_202401_202609'
    quality=json.loads((source/'quality_report.json').read_text(encoding='utf-8'))
    sourcepath=root/'data/每月数据对比表-美国+欧洲21.9-26.9.xlsx'
    cache=Path(cache);cache.mkdir(parents=True,exist_ok=True)
    metadata,recovered=read_metadata(sourcepath,quality,pd.read_csv(source/'skipped_source_rows.csv'))
    mapping=pd.read_csv(source/'source_mapping.csv',dtype={k:str for k in K})
    mapping=mapping.merge(metadata,on='源表行号',how='left',validate='one_to_one')
    # Only use one nonempty unified code when all mapped source rows agree; conflicts are audited.
    def code(s):
        v=s.dropna().astype(str);v=v[v.ne('')];return v.iloc[0] if v.nunique()==1 else ''
    meta=mapping.groupby(K,dropna=False).agg(统一编号=('统一编号',code),开发日期=('开发日期','min')).reset_index()
    monthly=pd.read_csv(source/'monthly_merged.csv',dtype={k:str for k in K})
    existing=monthly.drop_duplicates(K)[K+['类目','币种','上架日期']].merge(meta,on=K,how='left',validate='one_to_one')
    recovered_products=0
    if not recovered.empty:
        r=recovered.merge(metadata,on='源表行号',how='left',validate='many_to_one')
        rp=r.groupby(K,dropna=False).agg(类目=('类目','first'),币种=('币种','first'),上架日期=('上架日期','min'),统一编号=('统一编号',code),开发日期=('开发日期','min')).reset_index()
        # Existing keys are never duplicated; recovered rows are appended as source members below.
        new=rp.merge(existing[K],on=K,how='left',indicator=True);new=new[new['_merge']=='left_only'].drop(columns='_merge')
        recovered_products=len(new);existing=pd.concat([existing,new],ignore_index=True)
        sums=r.groupby(K+['年月'],dropna=False).agg(销量=('销量',lambda s:s.sum(min_count=1)),销售额=('销售额',lambda s:s.sum() if s.notna().all() else float('nan')),销量缺失来源行数=('销量',lambda s:int(s.isna().sum()))).reset_index()
        combined=pd.concat([monthly[K+['年月','销量','销售额','销量缺失来源行数']],sums],ignore_index=True)
        monthly=combined.groupby(K+['年月'],dropna=False).agg(销量=('销量',lambda s:s.sum(min_count=1)),销售额=('销售额',lambda s:s.sum() if s.notna().all() else float('nan')),销量缺失来源行数=('销量缺失来源行数','sum')).reset_index()
    products=canonical_products(existing)
    products['开发日期']=pd.to_datetime(products['开发日期'],errors='coerce')
    products.to_csv(cache/'源产品映射.csv',index=False,encoding='utf-8-sig')
    issues={
      'source_workbook':str(sourcepath),'source_snapshot_date':'2026-09','original_product_keys':quality['product_groups'],
      'product_keys_with_recovered_categories':len(products),'recovered_source_rows':int(recovered['源表行号'].nunique()) if len(recovered) else 0,
      'recovered_new_product_keys':recovered_products,'research_designs':int(products['研发款ID'].nunique()),
      'missing_launch_product_keys':int(products['上架日期'].isna().sum()),'missing_launch_designs':int(products.drop_duplicates('研发款ID')['首次上架月'].isna().sum()),
      'unified_code_product_keys':int(products['统一编号'].fillna('').ne('').sum()),
      'category_conflict_designs':int(existing.assign(研发款ID=products['研发款ID']).groupby('研发款ID')['类目'].nunique().gt(1).sum()),
      'metadata_code_conflicts':int(mapping.groupby(K)['统一编号'].nunique().gt(1).sum()),
      'excluded_other_source_rows':quality['rejected_rows']-int(recovered['源表行号'].nunique()) if len(recovered) else quality['rejected_rows'],
    }
    return products,monthly,issues
