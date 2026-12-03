"""将当前成本计算实际涉及的子配件采购库存展示到独立飞书表。"""
import csv
import json
import os
import subprocess
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
import sync_base
from cost import mapping_file, read_mappings, sku

ROOT=Path(__file__).resolve().parent
NAME='子配件采购中明细'
FIELDS=[{'name':name,'type':'number' if name in ['当前库存','采购中数量','关联组合数'] else 'text'} for name in ['子自定义SKU','子系统SKU','子配件产品名称','当前库存','采购中数量','关联组合数','关联组合SKU及每套用量','各仓库采购中明细','库存查询时间','数据状态']]

def prepare():
    inventory=json.loads((ROOT/'work/inventory.json').read_text(encoding='utf-8'))
    snapshot=json.loads((ROOT/'work/snapshot.json').read_text(encoding='utf-8'))
    source='results.json' if snapshot.get('inventory_source')=='live_listing_v1' else 'finance.json'
    finance=json.loads((ROOT/'work'/source).read_text(encoding='utf-8'))
    path=mapping_file(ROOT/'data')
    if snapshot.get('mapping_file') and snapshot['mapping_file'] != path.name:
        raise ValueError('组合映射已更换，请先重新查询并计算成本')
    mappings=read_mappings(path)
    parents={sku(row['自定义SKU']) for row in finance}&mappings.keys()
    references=defaultdict(dict)
    for parent in sorted(parents):
        for child,quantity in mappings[parent]: references[child][parent]=quantity
    raw=path.read_bytes()
    text=raw.decode('utf-16' if raw[:2] in (b'\xff\xfe',b'\xfe\xff') else 'utf-8-sig')
    metadata=defaultdict(lambda:{'names':set(),'ids':set()})
    for row in csv.DictReader(text.splitlines(),delimiter='\t' if '\t' in text.splitlines()[0] else ','):
        child=sku(row['子自定义SKU'])
        if sku(row['组合自定义SKU']) not in parents or child not in references: continue
        if row.get('子SKU产品名称'): metadata[child]['names'].add(row['子SKU产品名称'].strip())
        if row.get('子系统SKU'): metadata[child]['ids'].add(row['子系统SKU'].strip())
    stocks=defaultdict(lambda:defaultdict(Decimal))
    current_stocks=defaultdict(Decimal)
    counts=defaultdict(int)
    for row in inventory:
        child=sku(row['ClientSKU'])
        if child not in references: continue
        number=Decimal(str(row['ProcessingNum']))
        if not number.is_finite() or number<0: raise ValueError(f'采购数量无效 {child}')
        current=Decimal(str(row['GoodNum']))
        if not current.is_finite(): raise ValueError(f'当前库存无效 {child}')
        current_stocks[child]+=current
        warehouse=str(row.get('WareHouseName') or '未命名仓库')
        stocks[child][warehouse]+=number
        counts[child]+=1
        if row.get('SKU'): metadata[child]['ids'].add(str(row['SKU']))
    rows=[]
    if any(value < 0 for value in current_stocks.values()): raise ValueError('子配件跨仓当前库存汇总为负')
    for child,combos in sorted(references.items()):
        quantities=stocks[child]
        rows.append({'子自定义SKU':child,'子系统SKU':'；'.join(sorted(metadata[child]['ids'])),'子配件产品名称':'；'.join(sorted(metadata[child]['names'])),'采购中数量':float(sum(quantities.values())) if counts[child] else None,'关联组合数':len(combos),'关联组合SKU及每套用量':'\n'.join(f'{p} × {q}' for p,q in sorted(combos.items())),'各仓库采购中明细':'\n'.join(f'{warehouse}: {number}' for warehouse,number in sorted(quantities.items())),'库存查询时间':snapshot['queried_at'],'数据状态':'正常' if counts[child] else '接口无库存记录，不参与组合数判断'})
        rows[-1]['当前库存']=float(current_stocks[child]) if counts[child] else None
    (ROOT/'work/child-details.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
    with (ROOT/'work/子配件采购中明细.csv').open('w',encoding='utf-8-sig',newline='') as handle:
        writer=csv.DictWriter(handle,fieldnames=[f['name'] for f in FIELDS]); writer.writeheader(); writer.writerows(rows)
    # 独立按接口原行重算，验证唯一子配件表未重复或漏计采购数量。
    expected=defaultdict(Decimal)
    for row in inventory:
        if sku(row['ClientSKU']) in references: expected[sku(row['ClientSKU'])]+=Decimal(str(row['ProcessingNum']))
    assert len(rows)==len(references)==len({r['子自定义SKU'] for r in rows})
    assert all(Decimal(str(r['采购中数量']))==expected[r['子自定义SKU']] if r['采购中数量'] is not None else not counts[r['子自定义SKU']] for r in rows)
    expected_current=defaultdict(Decimal)
    for row in inventory:
        if sku(row['ClientSKU']) in references: expected_current[sku(row['ClientSKU'])]+=Decimal(str(row['GoodNum']))
    assert all(Decimal(str(r['当前库存']))==expected_current[r['子自定义SKU']] if r['当前库存'] is not None else not counts[r['子自定义SKU']] for r in rows)
    report={'children':len(rows),'combinations':len(parents),'positive_children':sum((r['采购中数量'] or 0)>0 for r in rows),'without_inventory_rows':sum(not counts[r['子自定义SKU']] for r in rows),'queried_at':snapshot['queried_at']}
    print(json.dumps(report,ensure_ascii=False),flush=True)
    return rows,report

def table_command(command,extra=None):
    result=subprocess.run(['node',str(sync_base.CLI),'base',command,'--base-token',sync_base.BASE,'--as','bot','--format','json',*(extra or [])],capture_output=True,encoding='utf-8',timeout=120,cwd=ROOT,env={**os.environ,'LARKSUITE_CLI_NO_UPDATE_NOTIFIER':'1'})
    if result.returncode: raise RuntimeError(result.stderr or result.stdout)
    envelope=json.loads(result.stdout)
    if not envelope.get('ok'): raise RuntimeError(envelope)
    return envelope['data']

def main():
    rows,report=prepare()
    tables=[]
    for offset in range(0,10000,100):
        data=table_command('+table-list',['--limit','100','--offset',str(offset)])
        tables.extend(data['tables'])
        if len(tables)>=data['total']: break
    matched=[t for t in tables if t['name']==NAME]
    if len(matched)>1: raise ValueError('同名表不唯一')
    if matched: table=matched[0]
    else:
        table=table_command('+table-create',['--name',NAME,'--fields',json.dumps(FIELDS,ensure_ascii=False)])
    (ROOT/'work/child-table.json').write_text(json.dumps(table,ensure_ascii=False,indent=2),encoding='utf-8')
    print('TABLE '+json.dumps(table,ensure_ascii=False),flush=True)
    sync_base.TABLE=table.get('id') or table.get('table_id') or table.get('table',{}).get('id')
    if not sync_base.TABLE: raise ValueError('创建表返回缺少ID')
    actual_fields={f['name']:f['type'] for f in sync_base.call('+field-list')['fields']}
    for field in FIELDS:
        if field['name'] not in actual_fields:
            sync_base.call('+field-create',field)
            actual_fields[field['name']]=field['type']
            print(f'创建字段 {field["name"]}',flush=True)
    if any(actual_fields.get(f['name'])!=f['type'] for f in FIELDS): raise ValueError('新表结构不匹配')
    existing=sync_base.list_records()
    by_sku={}
    for rid,fields in existing:
        child=sku(sync_base.text_cell(fields.get('子自定义SKU')))
        if not child: continue
        if child in by_sku: raise ValueError('目标子配件SKU重复')
        by_sku[child]=rid
    creates=[r for r in rows if r['子自定义SKU'] not in by_sku]
    updates=[(by_sku[r['子自定义SKU']],r) for r in rows if r['子自定义SKU'] in by_sku]
    for start in range(0,len(updates),200):
        data=sync_base.call('+record-batch-update',{'update_records':dict(updates[start:start+200])})
        if data.get('ignored_fields'): raise ValueError('更新字段被忽略')
        print(f'更新 {min(start+200,len(updates))}/{len(updates)}',flush=True)
    for start in range(0,len(creates),200):
        batch=creates[start:start+200]
        data=sync_base.call('+record-batch-create',{'create_records':batch})
        if len(data.get('record_id_list',[]))!=len(batch): raise ValueError('创建回执行数错误')
        print(f'创建 {start+len(batch)}/{len(creates)}',flush=True)
    received=sync_base.list_records()
    actual={sku(sync_base.text_cell(fields.get('子自定义SKU'))):fields for rid,fields in received}
    errors=[]
    for row in rows:
        found=actual.get(row['子自定义SKU'])
        if found is None: errors.append(row['子自定义SKU']); continue
        for field in FIELDS:
            name=field['name']
            equal=(found.get(name) is None if row[name] is None else found.get(name) is not None and Decimal(str(found.get(name)))==Decimal(str(row[name]))) if field['type']=='number' else sync_base.text_cell(found.get(name))==row[name]
            if not equal: errors.append(f'{row["子自定义SKU"]}:{name}')
    report.update({'table_id':sync_base.TABLE,'created':len(creates),'updated':len(updates),'verified':len(rows) if not errors else None,'errors':errors})
    (ROOT/'work/child-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
    if errors: raise ValueError('子配件表读回验证失败')

if __name__=='__main__': main()
