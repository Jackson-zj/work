import calendar, collections, csv, json, os, re, sys, time, urllib.request
from pathlib import Path
import openpyxl
from jijia_monthly_sales import JijiaMonthlySalesClient, normalize_page

ROOT = Path(__file__).parent / 'outputs' / 'monthly_sales_202401_202608'
ROOT.mkdir(parents=True, exist_ok=True)
SOURCE = Path('D:/workspace/Inventory Alert/data')
def extract():
    rows=[]; invalid=[]; counts={}
    for name,sheets in [('欧洲目标new.xlsx',['总DE','总UK']),('运营二部目标.xlsx',['总表'])]:
        wb=openpyxl.load_workbook(SOURCE/name,read_only=True,data_only=True)
        for sheet in sheets:
            it=wb[sheet].iter_rows(values_only=True); next(it); headers=list(next(it))
            indexes=[headers.index(k) for k in ['自定义SKU','ASIN','类目']]
            n=0
            for line,row in enumerate(it,3):
                vals=[str(row[i]).strip() if row[i] is not None else '' for i in indexes]
                if not any(vals): continue
                if not re.fullmatch('[A-Z0-9]{10}',vals[1]) or not vals[0]:
                    invalid.append([name,sheet,line,*vals]); continue
                rows.append(dict(zip(['sku','asin','category'],vals),source=sheet)); n+=1
            counts[name+' / '+sheet]=n
        wb.close()
    (ROOT/'products.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
    conflicts={}
    for a in sorted({r['asin'] for r in rows}):
        pairs=sorted({(r['sku'],r['category']) for r in rows if r['asin']==a})
        if len(pairs)>1: conflicts[a]=pairs
    print(json.dumps({'source_counts':counts,'unique_asins':len({r['asin'] for r in rows}),'invalid':invalid,'conflicts':conflicts},ensure_ascii=False),flush=True)
    (ROOT/'source_audit.json').write_text(json.dumps({'counts':counts,'invalid':invalid,'conflicts':conflicts},ensure_ascii=False,indent=2),encoding='utf-8')
    return rows

def load_jijia_settings():
    values={}
    for line in (SOURCE.parent/'.env').read_text(encoding='utf-8').splitlines():
        if '=' in line and not line.lstrip().startswith('#'):
            key,value=line.split('=',1);values[key.strip()]=value.strip().strip('"')
    return values

def run():
    rows=extract()
    if '--extract' in sys.argv:return
    settings=load_jijia_settings(); asins=sorted({r['asin'] for r in rows})
    client=JijiaMonthlySalesClient(
        settings['JIJIA_BASE_URL'],settings['JIJIA_APP_ID'],settings['JIJIA_APP_KEY'],
        min_interval=float(settings.get('JIJIA_MIN_REQUEST_INTERVAL_SECONDS','5')),
    )
    cache=ROOT/'raw_jijia'; cache.mkdir(exist_ok=True)
    def pull_month(year, month):
        ym=f'{year}-{month:02d}'; start=ym+'-01'; end=f'{ym}-{calendar.monthrange(year,month)[1]}'
        for bi,offset in enumerate(range(0,len(asins),client.BATCH_SIZE)):
            batch=asins[offset:offset+client.BATCH_SIZE]; page=1; seen=0; total=None
            while True:
                path=cache/f'{ym}_b{bi:02d}_p{page:03d}.json'
                if path.exists():data=json.loads(path.read_text(encoding='utf-8'))
                else:
                    api_data=client.fetch(batch,start,end,page)
                    records,current_total=normalize_page(api_data,set(batch))
                    data={'list':records,'pagination':{'current':page,'pageSize':client.PAGE_SIZE,'total':current_total}}
                    path.write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
                current_total=int(data['pagination']['total'])
                if total is None:total=current_total
                assert total==current_total, 'Pagination total changed'
                records=data['list']; assert len(records)<=client.PAGE_SIZE
                assert all(r['asin'] in batch for r in records),'Unexpected ASIN in response'
                seen+=len(records)
                if seen>=total:break
                assert records,'Empty page before total'
                page+=1
            assert seen==total
        print('Fetched '+ym,flush=True)
    months=[(y,m) for y in [2024,2025,2026] for m in range(1,9 if y==2026 else 13)]
    for args in months:
        pull_month(*args)
    import runpy
    runpy.run_path(str(Path(__file__).with_name('finalize_sales.py')),run_name='__main__')

if __name__=='__main__':run()
