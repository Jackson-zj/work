"""查询当前赛盒库存并生成可核验的成本记录。"""
import json
import os
import time
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo
import httpx
from dotenv import dotenv_values
from cost import amazon_file, read_amazon, mapping_file, read_mappings, purchase_quantity, money, sku, quantity
from country_cost import OVERSEAS_BY_COUNTRY, merge_countries, assign_overseas
from live_listing import hydrate_listings, query_listing_batches, LISTING_STATUSES
from europe_stock import deduplicate_europe,dedup_policy

ROOT = Path(__file__).resolve().parent
WORK = ROOT / 'work'
WORK.mkdir(exist_ok=True)
OVERSEAS_WAREHOUSE_IDS = [warehouse for warehouses in OVERSEAS_BY_COUNTRY.values() for warehouse in warehouses]

def save(name, data):
    (WORK/name).write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding='utf-8')

def query():
    config = json.loads(Path('D:/workspace/Local_Warehouse_Inventory_Summary/config.json').read_text(encoding='utf-8-sig'))['saihe']
    credentials = {**dotenv_values('D:/workspace/Inventory Alert/.env'), **dotenv_values('D:/workspace/Local_Warehouse_Inventory_Summary/.env'), **os.environ}
    client = httpx.Client(base_url='https://erpopenplatform.irobotbox.com', timeout=60)
    token = None
    def post(path, body):
        nonlocal token
        for attempt in range(4):
            try:
                response = client.post(path, json=body, headers={'Authorization':f'Bearer {token}'} if token else {})
                response.raise_for_status()
                payload = response.json()
                if payload.get('status') == 'unauthorized' and path != '/api/Authorize/Auth/GetToken':
                    token = authorize()
                    continue
                if payload.get('status') != 'success': raise ValueError(f'接口失败 {path}: {payload.get("status")}')
                return payload
            except (httpx.TransportError, httpx.HTTPStatusError) as error:
                if isinstance(error, httpx.HTTPStatusError) and error.response.status_code not in (429,500,502,503,504): raise
                if attempt == 3: raise
                time.sleep(2 ** attempt)
        raise RuntimeError('鉴权刷新失败')
    def authorize():
        result = post('/api/Authorize/Auth/GetToken', {'customerId':config['customerId'], 'clientId':credentials['SAIHE_CLIENT_ID'], 'clientSecret':credentials['SAIHE_CLIENT_SECRET']})
        if not result.get('token'): raise ValueError('鉴权无token')
        return result['token']
    token = authorize()
    source = amazon_file(ROOT/'data')
    rows, excluded = read_amazon(source, datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y-%m'),catalog_only=True,skip_static_zero=True)
    if not rows: raise ValueError('筛选后没有有效源记录')
    # 查询开始前使旧快照失效；仅所有分页成功后发布新快照。
    (WORK/'snapshot.json').unlink(missing_ok=True)
    def fetch_inventory(warehouse_ids, label):
        inventory = []
        page, total = 1, None
        while True:
            data = post('/api/Product/ProductInfo/GetBatchProductInventory', {'language':'zh_CN','input':{'customerID':config['customerId'],'startTime':'','endTime':'','sku':'','clientSKU':'','warehouseID':','.join(map(str,warehouse_ids)),'orderSourceSKU':'','orderSourceID':0,'asin':'','fnsku':'','pageSize':500,'currentPage':page}})['data']
            if total is not None and total != int(data['TotalCount']): raise ValueError(f'{label}分页总数变化')
            total = int(data['TotalCount'])
            inventory.extend(data['ProductInventoryList'])
            print(f'{label}分页 {page}/{data["TotalPages"]}',flush=True)
            if page >= int(data['TotalPages']): break
            page += 1
        if len(inventory) != total: raise ValueError(f'{label}分页数量错误')
        return inventory
    try:
        asins=sorted({r['ASIN'] for r in rows})
        listings=query_listing_batches(post,config['customerId'],asins,progress=lambda message:print(message,flush=True))
        save('listings.json',listings)
        if set(config['warehouseIds']) & set(OVERSEAS_WAREHOUSE_IDS): raise ValueError('本地仓与海外仓配置重叠')
        inventory = fetch_inventory(config['warehouseIds'], '本地仓')
        overseas = {country:fetch_inventory(warehouses, country+'海外仓') for country,warehouses in OVERSEAS_BY_COUNTRY.items()}
        save('finance.json', rows)
        save('source-excluded.json', excluded)
        save('inventory.json', inventory)
        save('overseas-inventory.json', overseas)
        save('snapshot.json', {'source_type':'amazon_base_info','source_file':source.name,'inventory_source':'live_listing_v1','catalog_filter':'static_double_zero','listing_statuses':LISTING_STATUSES,'europe_dedup_policy':dedup_policy(),
            'mapping_file':mapping_file(ROOT/'data').name,
            'queried_at':datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d %H:%M:%S'),
            'excluded_rows':len(excluded),'warehouse_ids':config['warehouseIds'],
            'overseas_warehouse_ids':OVERSEAS_WAREHOUSE_IDS,'overseas_by_country':OVERSEAS_BY_COUNTRY})
    finally: client.close()


def calculate():
    snapshot = json.loads((WORK/'snapshot.json').read_text(encoding='utf-8'))
    if snapshot.get('source_type') != 'amazon_base_info' or snapshot.get('overseas_by_country') != OVERSEAS_BY_COUNTRY or snapshot.get('inventory_source')!='live_listing_v1' or snapshot.get('catalog_filter')!='static_double_zero' or snapshot.get('listing_statuses')!=LISTING_STATUSES:
        raise ValueError('缓存快照不符合新数据源/海外仓口径，请先运行实时查询')
    if snapshot.get('europe_dedup_policy')!=dedup_policy():
        raise ValueError('缓存快照的欧洲店铺去重规则或别名配置已失效，请重新查询')
    catalog=json.loads((WORK/'finance.json').read_text(encoding='utf-8'))
    listings=json.loads((WORK/'listings.json').read_text(encoding='utf-8'))
    live_rows,listing_audit=hydrate_listings(catalog,listings)
    deduped,europe_audit=deduplicate_europe(live_rows)
    rows = merge_countries(deduped)
    inventory = json.loads((WORK/'inventory.json').read_text(encoding='utf-8'))
    overseas = json.loads((WORK/'overseas-inventory.json').read_text(encoding='utf-8'))
    path = mapping_file(ROOT/'data')
    if snapshot.get('mapping_file') and snapshot['mapping_file'] != path.name:
        raise ValueError('组合映射已更换，缓存快照失效，请重新查询')
    mappings = read_mappings(path)
    allocation_audit = assign_overseas(rows, overseas)
    totals, current_totals = defaultdict(Decimal), defaultdict(Decimal)
    negative_adjustments = set()
    for item in inventory:
        totals[sku(item['ClientSKU'])] += quantity(item['ProcessingNum'])
        current = quantity(item['GoodNum'], allow_negative=True)
        current_totals[sku(item['ClientSKU'])] += current
        if current < 0: negative_adjustments.add(sku(item['ClientSKU']))
    for value in current_totals.values(): quantity(value)
    results, issues = [], []
    for row in rows:
        notes = []
        fields = {k:v for k,v in row.items() if not k.startswith('_')}
        required = {child for child, _ in mappings.get(sku(row['自定义SKU']), [])} or {sku(row['自定义SKU'])}
        if required & negative_adjustments: notes.append('本地仓含负库存调整，按跨仓净汇总：'+'、'.join(sorted(required & negative_adjustments)))
        fields['库存查询时间'] = snapshot['queried_at']
        if row.get('_listing_missing'): notes.append('Listing未完整匹配，实时库存未知')
        local_stock = purchase_quantity(row['自定义SKU'],mappings,current_totals)
        fields['本地仓未发库存'] = float(local_stock) if local_stock is not None else None
        purchase = purchase_quantity(row['自定义SKU'],mappings,totals,current_totals)
        fields['采购数量'] = float(purchase) if purchase is not None else None
        for label, stocks in [('本地仓',current_totals)]:
            missing = [child for child, _ in mappings.get(sku(row['自定义SKU']), []) if sku(child) not in stocks]
            if missing: notes.append(label+'无库存记录子配件不参与组合判断：'+'、'.join(missing))
        if purchase is None: notes.append('所有子配件均无本地仓记录，采购数量未知')
        if fields['海外仓库存数量'] is None: notes.append('Listing未完整匹配，海外仓归属暂缓')
        elif row.get('_overseas_allocated_elsewhere'): notes.append('海外仓已归属其他ASIN，当前行不重复计入')
        price = row['采购单价']
        if price is None or Decimal(str(price)) < 0 or not Decimal(str(price)).is_finite():
            notes.append('采购单价无效')
            fields['采购单价'] = None
        for target, qty in [('可用库存成本','可用库存数量'),('在途库存成本','在途数量'),('采购成本','采购数量'),('本地仓未发库存成本','本地仓未发库存'),('海外仓占用成本','海外仓库存数量')]:
            fields[target] = money(fields[qty],price) if fields[qty] is not None and fields['采购单价'] is not None else None
        fields['数据状态'] = '；'.join(notes) or '正常'
        if notes: issues.append({'source_row':row['_source_row'], **fields})
        results.append(fields)
    save('results.json',results)
    save('issues.json',issues)
    save('overseas-allocation.json',allocation_audit)
    save('listing-match-audit.json',listing_audit)
    save('europe-dedup-audit.json',europe_audit)
    summary = {'records':len(results),'countries':dict(Counter(r['国家'] for r in results)),
        'issue_records':len(issues),'listing_rows':len(listings),'unmatched_catalog_rows':len(listing_audit['unmatched']),
        'inventory_rows':len(inventory),'overseas_inventory_rows':{country:len(items) for country,items in overseas.items()},'snapshot':snapshot}
    save('summary.json',summary)
    print(json.dumps(summary,ensure_ascii=False,indent=2),flush=True)

if __name__ == '__main__':
    import sys
    if '--cached' not in sys.argv: query()
    calculate()
