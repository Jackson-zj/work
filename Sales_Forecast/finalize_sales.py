import collections, csv, json
from prepare_sales import ROOT

products=json.loads((ROOT/'products.json').read_text(encoding='utf-8'))
lookup=collections.defaultdict(list)
for p in products:lookup[p['asin']].append(p)
totals=collections.Counter(); countries=collections.Counter(); rawcounts=collections.Counter(); nulls=collections.Counter()
seen=set(); unresolved=[]; resolutions=set()
raw_dir=ROOT/'raw_jijia'
for path in sorted(raw_dir.glob('*.json')):
    ym=path.name[:7]
    for r in json.loads(path.read_text(encoding='utf-8'))['list']:
        identity=(ym,r['asin'],r.get('clientSku',''),r['country']); assert identity not in seen,identity;seen.add(identity)
        rawcounts[ym]+=1
        if r['salesNum'] is None:nulls[ym]+=1;continue
        n=r['salesNum']; assert isinstance(n,(int,float)) and int(n)==n
        country=r['country']; assert country
        site=r.get('site') or ('UK' if country in ('GB','UK') else 'US' if country=='US' else 'DE')
        candidates=lookup[r['asin']]; pairs={(p['sku'],p['category']) for p in candidates}
        if len(pairs)>1:
            exact=[p for p in candidates if p['sku']==str(r.get('clientSku','')).strip()]
            if exact:candidates=exact
            preferred=[p for p in candidates if p['source']=={'US':'总表','UK':'总UK','DE':'总DE'}[site]]
            if preferred:candidates=preferred
            pairs={(p['sku'],p['category']) for p in candidates}
            if len(pairs)==1:resolutions.add((r['asin'],r.get('clientSku',''),site,*next(iter(pairs))))
        if len(pairs)!=1:unresolved.append([ym,r['asin'],r.get('clientSku',''),site,sorted(pairs)]);continue
        sku,category=next(iter(pairs))
        totals[sku,r['asin'],category,ym,site]+=int(n);countries[country]+=int(n)
assert not unresolved,unresolved[:20]
months=[f'{y}-{m:02d}' for y in (2024,2025,2026) for m in range(1,9 if y==2026 else 13)]
asins=sorted(lookup)
for ym in months:
    for bi in range((len(asins)+19)//20):
        pages=sorted(raw_dir.glob(f'{ym}_b{bi:02d}_p*.json'))
        assert pages,(ym,bi)
        data=[json.loads(p.read_text(encoding='utf-8')) for p in pages]
        assert [d['pagination']['current'] for d in data]==list(range(1,len(data)+1))
        assert all(d['pagination']['pageSize']==100 for d in data)
        assert sum(len(d['list']) for d in data)==data[0]['pagination']['total']
        assert all(d['pagination']['total']==data[0]['pagination']['total'] for d in data)
        assert all(r['asin'] in asins[bi*20:(bi+1)*20] for d in data for r in d['list'])
dest=ROOT/'产品月度销量_2024-01_2026-08.csv'
with dest.open('w',encoding='utf-8-sig',newline='') as f:
    w=csv.writer(f);w.writerow(['自定义SKU','ASIN','类目','年月','站点','销量'])
    for k,n in sorted(totals.items()):w.writerow([*k,n])
with dest.open(encoding='utf-8-sig',newline='') as f:
    reader=csv.DictReader(f); saved=list(reader)
    assert reader.fieldnames==['自定义SKU','ASIN','类目','年月','站点','销量']
assert len(saved)==len(totals)
assert sum(int(r['销量']) for r in saved)==sum(countries.values())
assert len({(r['自定义SKU'],r['ASIN'],r['年月'],r['站点']) for r in saved})==len(saved)
report={'source_asins':len(asins),'queried_months':months,'output_rows':len(saved),'asins_with_sales':len({r['ASIN'] for r in saved}),'total_sales':sum(countries.values()),'raw_records':sum(rawcounts.values()),'null_sales_skipped':sum(nulls.values()),'country_sales':dict(countries),'site_rows':dict(collections.Counter(r['站点'] for r in saved)),'months_with_data':sorted({r['年月'] for r in saved}),'months_without_data':[m for m in months if m not in {r['年月'] for r in saved}],'zero_sales_rows':sum(int(r['销量'])==0 for r in saved),'resolved_mappings':sorted(resolutions),'page_count':len(list(raw_dir.glob('*.json')))}
(ROOT/'validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False,indent=2))
