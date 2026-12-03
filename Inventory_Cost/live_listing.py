"""用赛盒实时Listing填充目录；不使用CSV静态数量。"""
from collections import defaultdict
from cost import sku, normalize_shop, quantity

LIVE_FIELDS={'可用库存数量':'AvailableInventory','FBA采购中数量':'Purchasing','运输途中数量':'Delivering'}
LISTING_STATUSES=[0,1]


def query_listing_batches(post,customer_id,asins,progress=print):
    listings=[]
    for status in LISTING_STATUSES:
        for start in range(0,len(asins),200):
            count,page,expected=0,1,None
            while True:
                payload=post('/api/Listing/AmazonProductBase/GetAmazonBaseInformationList',{'language':'zh_CN','input':{'customerID':customer_id,'orderSourceID':0,'asins':asins[start:start+200],'skus':[],'orderSourceSKUs':[],'status':status,'onSelfStartTime':'','onSelfEndTime':'','updateStartTime':'','updateEndTime':'','pageIndex':page,'pageSize':200}})['data']
                batch=payload['AmazonBaseInfomationList']
                total=int(payload['RecordCount'])
                if expected is not None and total!=expected: raise ValueError('Listing分页总数变化')
                expected=total
                listings.extend(batch)
                count+=len(batch)
                if count>=total:
                    if count!=total: raise ValueError('Listing分页数量错误')
                    break
                if not batch: raise ValueError('Listing分页提前结束')
                page+=1
            progress(f'Listing status={status} ASIN批次 {start//200+1}/{(len(asins)+199)//200}: {count}')
    return listings


def hydrate_listings(catalog, listings):
    unique={}
    for item in listings:
        ident=item.get('ListingID')
        if not ident: raise ValueError('ListingID缺失')
        if ident in unique and unique[ident]!=item: raise ValueError(f'ListingID数据冲突: {ident}')
        unique[ident]=item
    ids,names=defaultdict(list),defaultdict(list)
    for item in unique.values():
        prefix=(sku(item.get('ASIN')),sku(item.get('ClientSKU')))
        ids[(*prefix,str(item.get('OrderSourceID') or '').strip())].append(item)
        names[(*prefix,normalize_shop(item.get('OrderSourceName')))].append(item)
    rows,unmatched=[],[]
    used=set()
    for source in catalog:
        row=dict(source)
        prefix=(sku(row['ASIN']),sku(row['自定义SKU']))
        sid=row.get('_order_source_id')
        matched=ids.get((*prefix,sid),[]) if sid else names.get((*prefix,normalize_shop(row['店铺'])),[])
        for item in matched:
            if item['ListingID'] in used: raise ValueError('同一Listing匹配多个目录记录')
            used.add(item['ListingID'])
        row['_listing_missing']=not bool(matched)
        for target,original in LIVE_FIELDS.items():
            row[target]=float(sum((quantity(i[original]) for i in matched))) if matched else None
        row['在途数量']=row['FBA采购中数量']+row['运输途中数量'] if matched else None
        if not matched: unmatched.append({'ASIN':row['ASIN'],'自定义SKU':row['自定义SKU'],'店铺':row['店铺'],'source_row':row['_source_row']})
        rows.append(row)
    return rows,{'unmatched':unmatched,'unique_listing_rows':len(unique),'matched_listing_rows':len(used),'catalog_rows':len(catalog)}
