"""国家汇总与成品海外仓唯一归属；子配件只由本地仓计算使用。"""
from collections import defaultdict
from decimal import Decimal
from cost import sku, quantity

OVERSEAS_BY_COUNTRY = {'US':[3758,1005,3560], 'DE':[963], 'UK':[3567]}
EUROPE = {'DE','FR','ES','IT','NL'}


def country_key(row):
    return (row['统计时间'],row['国家'],sku(row['ASIN']),sku(row['自定义SKU']))


def merge_countries(rows):
    merged = {}
    for source in rows:
        country = 'DE' if source['国家'] in EUROPE else source['国家']
        if country not in OVERSEAS_BY_COUNTRY: raise ValueError(f'国家不能归类: {source["国家"]}')
        row = {k:v for k,v in source.items() if k != '店铺'}
        row['国家'] = country
        key = country_key(row)
        if key not in merged:
            merged[key] = row
        else:
            old = merged[key]
            if old['采购单价'] != row['采购单价']: raise ValueError(f'国家汇总采购单价冲突: {key}')
            old['_listing_missing']=old.get('_listing_missing',False) or row.get('_listing_missing',False)
            for field in ['可用库存数量','FBA采购中数量','运输途中数量','在途数量']:
                if field not in old and field not in row: continue
                old[field] = None if old.get(field) is None or row.get(field) is None else float(quantity(old[field]) + quantity(row[field]))
    return [merged[key] for key in sorted(merged) if merged[key].get('_listing_missing') or
            merged[key]['可用库存数量'] is None or merged[key]['在途数量'] is None or
            merged[key]['可用库存数量']!=0 or merged[key]['在途数量']!=0]


def assign_overseas(rows, inventory):
    """分配结果写入rows；返回每个国家SKU的归属及无有效源ASIN的库存。"""
    if set(inventory) != set(OVERSEAS_BY_COUNTRY): raise ValueError('海外仓快照国家不完整')
    stocks = {}
    for country, items in inventory.items():
        totals = defaultdict(Decimal)
        for item in items: totals[sku(item['ClientSKU'])] += quantity(item['GoodNum'])
        stocks[country] = totals
    candidates = defaultdict(list)
    for row in rows: candidates[(row['国家'],sku(row['自定义SKU']))].append(row)
    assignments,deferred = [],[]
    for (country, product), group in sorted(candidates.items()):
        if any(r['可用库存数量'] is None or r['在途数量'] is None for r in group):
            total=stocks[country].get(product,Decimal(0))
            for row in group:
                row['海外仓库存数量']=None if total else 0
                row['海外仓归属ASIN']=''
                row['海外仓归属说明']='Listing未完整匹配，暂缓海外仓归属' if total else '海外仓库存为0'
            deferred.append({'国家':country,'自定义SKU':product,'海外仓库存数量':float(total),'原因':'候选ASIN的Listing匹配不完整'})
            continue
        def score(row): return quantity(row['可用库存数量']) + quantity(row['在途数量'])
        ranked = sorted(group, key=lambda r:(-score(r),sku(r['ASIN'])))
        owner = ranked[0]
        tied = len(ranked)>1 and score(ranked[1])==score(owner)
        exists = product in stocks[country]
        total = stocks[country].get(product,Decimal(0))
        reason = '可用库存+在途数量最多'
        if tied: reason = '可用库存+在途数量并列，按ASIN升序选择'
        for row in group:
            row['海外仓库存数量'] = float(total) if row is owner else 0
            row['_overseas_allocated_elsewhere'] = row is not owner and total>0
            row['海外仓归属ASIN'] = owner['ASIN']
            row['海外仓归属说明'] = reason if row is owner else f'海外仓库存归属{owner["ASIN"]}；'+reason
        assignments.append({'国家':country,'自定义SKU':product,'归属ASIN':owner['ASIN'],
            '比较库存':float(score(owner)),'海外仓库存数量':float(total),'候选ASIN数':len(group),'并列':tied,'有库存记录':exists})
    unassigned = [{'国家':country,'自定义SKU':product,'海外仓库存数量':float(number)}
        for country, totals in stocks.items() for product, number in sorted(totals.items())
        if (country,product) not in candidates and number != 0]
    return {'assignments':assignments,'unassigned':unassigned,'deferred':deferred}
