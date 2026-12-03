"""欧洲同店铺跨站库存按字段最大值计一次，US和UK不受影响。"""
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path
from cost import normalize_shop,sku,quantity
from country_cost import EUROPE

ALIASES_FILE=Path(__file__).resolve().parent/'europe-shop-aliases.json'
FIELDS=['可用库存数量','FBA采购中数量','运输途中数量']


def dedup_policy():
    return {'algorithm':'europe_shop_field_max_v1','aliases_sha256':hashlib.sha256(ALIASES_FILE.read_bytes()).hexdigest()}


def shop_identity(name,aliases=None):
    aliases=json.loads(ALIASES_FILE.read_text(encoding='utf-8')) if aliases is None else aliases
    parts=re.split(r'[-:：\s]+',str(name).strip().upper())
    base=normalize_shop('-'.join(p for p in parts if p and p not in EUROPE|{'US','UK'}))
    return normalize_shop(aliases.get(base,base))


def deduplicate_europe(rows):
    aliases=json.loads(ALIASES_FILE.read_text(encoding='utf-8'))
    groups=defaultdict(list)
    result=[]
    for row in rows:
        if row['国家'] not in EUROPE:
            result.append(dict(row))
            continue
        base=shop_identity(row['店铺'],aliases)
        key=(row['统计时间'],base,sku(row['ASIN']),sku(row['自定义SKU']))
        groups[key].append(row)
    audit=[]
    for key,group in sorted(groups.items()):
        if len({r['采购单价'] for r in group})!=1: raise ValueError(f'共享店铺采购单价冲突: {key}')
        row=dict(group[0])
        row['国家']='DE'
        row['_europe_shop']=key[1]
        missing=any(r.get('_listing_missing',False) or any(r.get(f) is None for f in FIELDS) for r in group)
        row['_listing_missing']=missing
        record={'统计时间':key[0],'欧洲店铺主体':key[1],'ASIN':key[2],'自定义SKU':key[3],
                '站点数':len(group),'站点':[{'国家':r['国家'],'店铺':r['店铺']} for r in group],'字段':{}}
        for field in FIELDS:
            values=[{'国家':r['国家'],'店铺':r['店铺'],'数值':r.get(field)} for r in group]
            value=None if missing else max(quantity(r[field]) for r in group)
            row[field]=float(value) if value is not None else None
            record['字段'][field]={'原始值':values,'去重值':row[field],
                '取值来源':[r['店铺'] for r in group if value is not None and quantity(r[field])==value]}
        row['在途数量']=row['FBA采购中数量']+row['运输途中数量'] if not missing else None
        result.append(row);audit.append(record)
    return result,{'policy':dedup_policy(),'groups':audit,'input_europe_rows':sum(len(g) for g in groups.values()),'output_europe_shop_rows':len(groups)}
