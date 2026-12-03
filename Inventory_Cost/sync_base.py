"""通过已安装飞书 CLI 串行同步，保留未知记录并完整读回验证。"""
import json
import os
import subprocess
import time
from pathlib import Path
from country_cost import country_key as record_key

ROOT = Path(__file__).resolve().parent
BASE = 'DR1zbZjhpaoGwcsFz9HcmV9qn0c'
TABLE_NAME = '库存成本-国家汇总'
TABLE = TABLE_NAME
CLI = Path(os.environ['APPDATA']) / 'npm/node_modules/@larksuite/cli/scripts/run.js'
TEXT_FIELDS = ['ASIN','自定义SKU','产品名称','统计时间','国家','库存查询时间','数据状态','海外仓归属ASIN','海外仓归属说明']
NUMBER_FIELDS = ['采购单价','可用库存数量','可用库存成本','FBA采购中数量','运输途中数量','在途数量','在途库存成本','本地仓未发库存','本地仓未发库存成本','采购数量','采购成本','海外仓库存数量','海外仓占用成本']
RETIRED_STATUS = '本批无有效源记录，库存与成本已清零'

def text_cell(value):
    if value is None: return ''
    if isinstance(value,list): return ''.join(text_cell(v) for v in value)
    if isinstance(value,dict): return text_cell(value.get('text',value.get('value',value.get('name',''))))
    return str(value)

def call(command, payload=None, extra=None, include_table=True):
    args = ['node',str(CLI),'base',command,'--base-token',BASE,*(['--table-id',TABLE] if include_table else []),'--as','bot','--format','json',*(extra or [])]
    file = ROOT/'work/base-payload.json'
    if payload is not None:
        file.write_text(json.dumps(payload,ensure_ascii=False),encoding='utf-8')
        args += ['--json','@work/base-payload.json']
    env = {**os.environ,'LARKSUITE_CLI_NO_UPDATE_NOTIFIER':'1','LARKSUITE_CLI_NO_SKILLS_NOTIFIER':'1'}
    for attempt in range(4):
        result = subprocess.run(args,cwd=ROOT,env=env,capture_output=True,encoding='utf-8',timeout=120)
        if result.returncode == 0:
            envelope=json.loads(result.stdout)
            if envelope.get('ok'): return envelope['data']
        if '1254291' not in result.stderr+result.stdout or attempt == 3: raise RuntimeError(result.stderr or result.stdout)
        time.sleep(2**attempt)

def list_records():
    rows=[]
    for offset in range(0,1000000,200):
        data=call('+record-list',extra=['--limit','200','--offset',str(offset)])
        if len(data['data']) != len(data['record_id_list']): raise ValueError('飞书返回行数与ID不一致')
        rows.extend((rid,dict(zip(data['fields'],values))) for rid,values in zip(data['record_id_list'],data['data']))
        if not data.get('has_more'): return rows
    raise ValueError('分页超限')

def plan_sync(desired,existing):
    by_key={}
    for rid,fields in existing:
        key=existing_key(fields)
        if key is None: continue
        if key in by_key: raise ValueError(f'目标表重复主键: {key}')
        by_key[key]=rid
    creates,updates=[],[]
    for row in desired:
        rid=by_key.get(record_key(row))
        if rid: updates.append((rid,row))
        else: creates.append(row)
    return creates,updates

def existing_key(fields):
    names=['ASIN','自定义SKU','国家','统计时间']
    if not all(text_cell(fields.get(f)) for f in names): return None
    return record_key({f:text_cell(fields.get(f)) for f in names})

def retirement_updates(desired, existing):
    keys={record_key(row) for row in desired}
    months={key[0] for key in keys}
    retired=[]
    for rid,fields in existing:
        key=existing_key(fields)
        if key is None or key in keys or key[0] not in months or key[1] not in {'US','UK','DE'}: continue
        row={name:0 for name in NUMBER_FIELDS if name!='采购单价'}
        row.update(dict(zip(['统计时间','国家','ASIN','自定义SKU'],key)))
        row.update({'数据状态':RETIRED_STATUS,'海外仓归属ASIN':'','海外仓归属说明':'本批无有效源记录',
                    '库存查询时间':desired[0].get('库存查询时间','')})
        retired.append((rid,row))
    return retired

def active_key_errors(desired, existing):
    keys={record_key(row) for row in desired}
    months={key[0] for key in keys}
    active=set()
    for _,row in existing:
        key=existing_key(row)
        if key and key[0] in months and key[1] in {'US','UK','DE'} and text_cell(row.get('数据状态'))!=RETIRED_STATUS:
            active.add(key)
    return [{'key':key,'error':'当月有效主键集合不一致'} for key in sorted(active ^ keys)]

def ensure_country_table():
    tables=[]
    for offset in range(0,10000,100):
        data=call('+table-list',extra=['--limit','100','--offset',str(offset)],include_table=False)
        tables.extend(data['tables'])
        if len(tables)>=data['total']: break
    else: raise ValueError('表目录分页超限')
    matched=[t for t in tables if t['name']==TABLE_NAME]
    if len(matched)>1: raise ValueError('国家汇总表同名不唯一')
    if matched: table=matched[0]
    else:
        fields=[{'name':name,'type':'text' if name in TEXT_FIELDS else 'number'} for name in TEXT_FIELDS+NUMBER_FIELDS]
        table=call('+table-create',extra=['--name',TABLE_NAME,'--fields',json.dumps(fields,ensure_ascii=False)],include_table=False)
    table_id=table.get('id') or table.get('table_id') or table.get('table',{}).get('id')
    if not table_id: raise ValueError('国家汇总表缺少ID')
    return table_id

def main():
    global TABLE
    desired=json.loads((ROOT/'work/results.json').read_text(encoding='utf-8'))
    if not desired or len({record_key(r) for r in desired}) != len(desired): raise ValueError('结果为空或主键重复')
    if any('店铺' in r or r['国家'] not in {'US','UK','DE'} or '海外仓归属ASIN' not in r for r in desired):
        raise ValueError('结果不符合国家汇总口径，请重新查询计算')
    TABLE=ensure_country_table()
    (ROOT/'work/country-table.json').write_text(json.dumps({'id':TABLE,'name':TABLE_NAME,'base':BASE},ensure_ascii=False,indent=2),encoding='utf-8')
    print(f'国家汇总表 {TABLE}',flush=True)
    structures=call('+field-list')['fields']
    fields={f['name']:f for f in structures}
    for name in TEXT_FIELDS+NUMBER_FIELDS:
        kind='text' if name in TEXT_FIELDS else 'number'
        if name in fields:
            if fields[name]['type'] != kind: raise ValueError(f'字段类型不匹配 {name}')
        else:
            call('+field-create',{'name':name,'type':kind})
            print(f'创建字段 {name}',flush=True)
    before=list_records()
    creates,updates=plan_sync(desired,before)
    retirements=retirement_updates(desired,before)
    updates+=retirements
    receipts=[]
    for start in range(0,len(updates),200):
        batch=updates[start:start+200]
        data=call('+record-batch-update',{'update_records':dict(batch)})
        if data.get('ignored_fields'): raise ValueError('更新字段被忽略')
        receipts.append({'updated':len(batch),'data':data})
        print(f'更新 {start+len(batch)}/{len(updates)}',flush=True)
    for start in range(0,len(creates),200):
        batch=creates[start:start+200]
        # 本机 CLI 1.0.84 的 --help 明确要求 create_records；使用实际命令契约。
        data=call('+record-batch-create',{'create_records':batch})
        if len(data.get('record_id_list',[])) != len(batch): raise ValueError('创建回执行数错误')
        receipts.append({'created':len(batch),'record_ids':data['record_id_list']})
        (ROOT/'work/write-receipts.json').write_text(json.dumps(receipts,ensure_ascii=False,indent=2),encoding='utf-8')
        print(f'创建 {start+len(batch)}/{len(creates)}',flush=True)
    existing=list_records()
    rows={existing_key(row):row for _,row in existing if existing_key(row) is not None}
    errors=active_key_errors(desired,existing)
    for expected in desired+[row for _,row in retirements]:
        actual=rows.get(record_key(expected))
        if actual is None: errors.append({'key':record_key(expected),'error':'缺失'}); continue
        for field,value in expected.items():
            received=text_cell(actual.get(field)) if field in TEXT_FIELDS else actual.get(field)
            if field in TEXT_FIELDS:
                equal=received==str(value or '')
            elif value is None:
                equal=received is None
            else:
                equal=received is not None and abs(float(received)-float(value))<=max(1e-7,abs(float(value))*1e-12)
            if not equal: errors.append({'key':record_key(expected),'field':field,'expected':value,'actual':received})
    failed={tuple(e['key']) for e in errors}
    report={'table_id':TABLE,'desired':len(desired),'created':len(creates),'updated':len(updates),'retired':len(retirements),'table_rows':len(existing),
            'verified':sum(record_key(row) not in failed for row in desired),
            'retired_verified':sum(record_key(row) not in failed for _,row in retirements),'errors':errors}
    (ROOT/'work/base-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
    if errors: raise ValueError('飞书读回验证失败')

if __name__=='__main__': main()
