"""财务源数据、店铺匹配和采购成本的纯计算。"""
import csv
import re
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

def sku(value): return str(value or '').strip().upper()

def normalize_shop(value):
    return re.sub(r'[-:：\s]+', '-', str(value or '').strip()).upper()

def match_listings(source, rows, aliases=None):
    found = {}
    candidates=[]
    for row in rows:
        if sku(row.get('ASIN')) != sku(source['ASIN']): continue
        target = (aliases or {}).get(source['店铺'],source['店铺'])
        if normalize_shop(row.get('OrderSourceName')) != normalize_shop(target): continue
        candidates.append(row)
        if sku(row.get('ClientSKU')) != sku(source['自定义SKU']): continue
        ident = row.get('ListingID')
        if not ident: raise ValueError('ListingID缺失')
        if ident in found and found[ident] != row: raise ValueError('ListingID数据冲突')
        found[ident] = row
    if not found and source.get('_msku'):
        changed={row['ListingID']:row for row in candidates if sku(row.get('OrderSourceSKU'))==sku(source['_msku'])}
        if len(changed)==1: return list(changed.values())
    return list(found.values())

def purchase_quantity(parent, mappings, inventory, current_inventory=None):
    if current_inventory is not None:
        required = {sku(child) for child, _ in mappings.get(sku(parent), [])} or {sku(parent)}
        combined = {child: Decimal(str(inventory.get(child, 0))) + Decimal(str(current_inventory.get(child, 0)))
                    for child in required if child in inventory or child in current_inventory}
        total = purchase_quantity(parent, mappings, combined)
        current = purchase_quantity(parent, mappings, current_inventory)
        return total - current if total is not None and current is not None else None
    children = mappings.get(sku(parent))
    if not children: return inventory.get(sku(parent), 0)
    quantities = [int(Decimal(str(inventory[sku(child)])) // Decimal(str(qty)))
                  for child, qty in children if sku(child) in inventory]
    return min(quantities) if quantities else None

def money(quantity, price):
    return float((Decimal(str(quantity)) * Decimal(str(price))).quantize(Decimal('.01'), rounding=ROUND_HALF_UP))

def record_key(row): return (row['统计时间'], row['店铺'], sku(row['ASIN']), sku(row['自定义SKU']))

def unique_records(rows):
    result = {}
    for row in rows:
        key = record_key(row)
        if key in result and result[key]['采购单价'] != row['采购单价']: raise ValueError(f'采购单价冲突: {key}')
        result.setdefault(key, row)
    return list(result.values())

def finance_file(directory):
    files = sorted(path for path in Path(directory).glob('*.xlsx')
                   if path.is_file() and not path.name.startswith('~$'))
    if len(files) != 1:
        raise ValueError(f'财务源文件应恰好有一个（排除Excel临时文件），实际{len(files)}个: {[p.name for p in files]}')
    return files[0]


def read_finance(path):
    import openpyxl
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    sheet = workbook['广告调整版']
    values = iter(sheet.values)
    header = next(values)
    names = ['ASIN','自定义SKU','产品名称','统计时间','店铺:站点','采购单价','MSKU']
    indices = {n:header.index(n) for n in names}
    rows, excluded = [], []
    for number, values in enumerate(values, 2):
        row = {n:values[i] for n,i in indices.items()}
        if not re.fullmatch(r'[A-Z0-9]{10}', sku(row['ASIN'])) or not re.search(r':(US|UK|DE)$', str(row['店铺:站点'])):
            if any(values): excluded.append(number)
            continue
        row['ASIN'] = sku(row['ASIN'])
        row['店铺'] = row.pop('店铺:站点')
        row['自定义SKU'] = str(row['自定义SKU'] or '').strip()
        row['产品名称'] = str(row['产品名称'] or '')
        row['国家'] = row['店铺'].rsplit(':',1)[-1]
        row['_source_row'] = number
        row['_msku'] = str(row.pop('MSKU') or '')
        rows.append(row)
    workbook.close()
    months = {str(r['统计时间'])[:7] for r in rows if re.match(r'^\d{4}-\d{2}', str(r['统计时间']))}
    if len(months) != 1: raise ValueError(f'财务月份不唯一: {months}')
    month = next(iter(months))
    for row in rows:
        row['_month_inferred'] = not bool(row['统计时间'])
        row['统计时间'] = str(row['统计时间'])[:7] if row['统计时间'] else month
    return unique_records(rows), excluded

def read_mappings(path):
    raw = Path(path).read_bytes()
    encoding = 'utf-16' if raw[:2] in (b'\xff\xfe', b'\xfe\xff') else 'utf-8-sig'
    text = raw.decode(encoding)
    rows = csv.DictReader(text.splitlines(), delimiter='\t' if '\t' in text.splitlines()[0] else ',')
    groups = defaultdict(dict)
    for row in rows:
        parent, child = sku(row['组合自定义SKU']), sku(row['子自定义SKU'])
        if not parent: continue
        qty = Decimal(row['SkuNum'])
        if not parent or not child or not qty.is_finite() or qty <= 0: raise ValueError('组合映射无效')
        if child in groups[parent] and groups[parent][child] != qty: raise ValueError(f'组合用量冲突 {parent}/{child}')
        groups[parent][child] = qty
    return {parent:list(children.items()) for parent, children in groups.items()}


def csv_rows(path):
    raw = Path(path).read_bytes()
    text = raw.decode('utf-16' if raw[:2] in (b'\xff\xfe', b'\xfe\xff') else 'utf-8-sig')
    return csv.DictReader(text.splitlines(), delimiter='\t' if '\t' in text.splitlines()[0] else ',')


def mapping_file(directory):
    files = [p for p in Path(directory).glob('*.csv')
             if {'组合自定义SKU','子自定义SKU','SkuNum'} <= set(csv_rows(p).fieldnames or [])]
    if len(files) != 1: raise ValueError(f'组合映射文件应恰好有一个，实际{len(files)}个')
    return files[0]


def amazon_file(directory):
    files = sorted(Path(directory).glob('amazon_base_info*.csv'))
    if len(files) != 1: raise ValueError(f'amazon_base_info源文件应恰好有一个，实际{len(files)}个')
    return files[0]


def quantity(value, allow_negative=False):
    try: number = Decimal(str(value))
    except Exception as error: raise ValueError(f'库存数量无效: {value!r}') from error
    if not number.is_finite() or (number < 0 and not allow_negative): raise ValueError(f'库存数量无效: {value!r}')
    return number


def read_amazon(path, month, catalog_only=False, skip_static_zero=False):
    reader = csv_rows(path)
    required = {'OrderSourceName','ASIN','ClientSKU','ProcurePrice','AvailableInventory','On-Way'}
    if not required <= set(reader.fieldnames or []): raise ValueError('amazon_base_info字段缺失')
    records, excluded = {}, []
    for number, raw in enumerate(reader, 2):
        available, on_way = (Decimal(0),Decimal(0)) if catalog_only and not skip_static_zero else (quantity(raw['AvailableInventory']), quantity(raw['On-Way']))
        if (not catalog_only or skip_static_zero) and available == 0 and on_way == 0:
            excluded.append({'source_row':number,'reason':'可用库存与在途库存均为0'})
            continue
        if not all(str(raw.get(f) or '').strip() for f in ['ASIN','ClientSKU','OrderSourceName']):
            excluded.append({'source_row':number,'reason':'ASIN、SKU或店铺缺失','source':raw})
            continue
        try:
            price = Decimal(raw['ProcurePrice'])
            if not price.is_finite() or price < 0: price = None
        except Exception: price = None
        shop = raw['OrderSourceName'].strip()
        country = re.search(r'(?:^|[-:：\s])(US|UK|DE|FR|ES|IT|NL|BE|SE|PL|CA|MX|JP|AU|AE|SA|IN|BR|TR|SG)(?=$|[-:：\s])', shop.upper())
        row = {'ASIN':sku(raw['ASIN']),'自定义SKU':raw['ClientSKU'].strip(),'店铺':shop,
               '国家':country.group(1) if country else '未知','产品名称':raw.get('ProductNameCN') or raw.get('Title') or '',
               '统计时间':month,'采购单价':float(price) if price is not None else None,
               '可用库存数量':float(available),'在途数量':float(on_way),'_source_row':number}
        key = record_key(row)
        if catalog_only:
            row['_order_source_id'] = str(raw.get('OrderSourceID') or '').strip()
            key=(row['统计时间'],row['_order_source_id'] or normalize_shop(shop),row['ASIN'],sku(row['自定义SKU']))
        if key in records:
            old = records[key]
            if old['采购单价'] != row['采购单价']: raise ValueError(f'采购单价冲突: {key}')
            old['可用库存数量'] = float(Decimal(str(old['可用库存数量'])) + available)
            old['在途数量'] = float(Decimal(str(old['在途数量'])) + on_way)
        else: records[key] = row
    return list(records.values()), excluded
