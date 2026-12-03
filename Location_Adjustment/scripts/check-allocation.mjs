import fs from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {execFileSync} from 'node:child_process';
import {candidate,decode,evaluate,sameInputs,scalar,normalizeSku} from '../src/allocation.mjs';
import {getSaiheToken,fetchInventory} from 'file:///D:/workspace/Local_Warehouse_Inventory_Summary/src/saihe.mjs';
import {parseEnvText} from 'file:///D:/workspace/Local_Warehouse_Inventory_Summary/src/inventory-sync.mjs';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');process.chdir(root);
const dry=process.argv.includes('--dry-run');
const base='DYWGbXIVLaLx8Uszp5SckYJun4b',table='tbl4VDG4S37h6Pqo';
const cli=path.join(process.env.APPDATA,'npm/node_modules/@larksuite/cli/scripts/run.js');
const stamp=new Date().toISOString().replace(/[:.]/g,'-');
await fs.mkdir('logs',{recursive:true});await fs.mkdir('work',{recursive:true});
const log=async message=>{const line=`${new Date().toLocaleString('sv-SE',{timeZone:'Asia/Shanghai'})} ${message}`;console.log(line);await fs.appendFile('logs/allocation-check.log',line+'\n');};
function lark(command,args=[]){
 const out=execFileSync(process.execPath,[cli,'base',command,'--base-token',base,'--table-id',table,'--as','bot','--format','json',...args],{encoding:'utf8',timeout:120000,maxBuffer:32*1024*1024,windowsHide:true,env:{...process.env,LARKSUITE_CLI_NO_UPDATE_NOTIFIER:'1',LARKSUITE_CLI_NO_SKILLS_NOTIFIER:'1'},stdio:['ignore','pipe','pipe']});
 const result=JSON.parse(out.replace(/^\uFEFF/,''));if(!result.ok)throw Error('飞书请求失败');return result.data;
}
function list(){const rows=[];let offset=0;for(let page=0;page<10000;page++){
 const d=lark('+record-list',['--offset',String(offset),'--limit','200']);const batch=decode(d);rows.push(...batch);
 if(!d.has_more){if(new Set(rows.map(r=>r.record_id)).size!==rows.length)throw Error('分页出现重复记录');return rows;}
 if(!batch.length)throw Error('分页无进展');offset+=batch.length;
}throw Error('分页超出安全上限');}
let lock;
try{
 lock=await fs.open('work/allocation.lock','wx');await lock.writeFile(String(process.pid));
 await log(`START mode=${dry?'preview':'write'}`);
 const schema=lark('+field-list');for(const name of ['自定义SKU','调出仓库','调入仓库','调拨数量','系统SKU','调出库位','调入库位','状态','备注'])if(!schema.fields.some(f=>f.name===name))throw Error('字段缺失：'+name);
 const status=schema.fields.find(f=>f.name==='状态');for(const value of ['待确认','待处理'])if(!status.options?.some(o=>o.name===value))throw Error('状态选项缺失');
 const records=list(),targets=records.filter(candidate);await log(`records=${records.length} candidates=${targets.length}`);
 if(targets.length){
 const project='D:/workspace/Local_Warehouse_Inventory_Summary';const cfg=JSON.parse(await fs.readFile(project+'/config.json','utf8'));const env=parseEnvText(await fs.readFile(project+'/.env','utf8'));
 const token=await getSaiheToken({customerId:cfg.saihe.customerId,clientId:env.SAIHE_CLIENT_ID,clientSecret:env.SAIHE_CLIENT_SECRET});
 const inventory={};for(const sku of new Set(targets.map(r=>normalizeSku(r.自定义SKU)).filter(Boolean))){inventory[sku]=await fetchInventory({customerId:cfg.saihe.customerId,warehouseIds:cfg.saihe.warehouseIds,token,requestOptions:{fetchFn:(url,opts)=>{const body=JSON.parse(opts.body);body.input.clientSKU=sku;return fetch(url,{...opts,body:JSON.stringify(body)});}}});}
 const plan=targets.map(r=>({record_id:r.record_id,ID:r.ID,sku:r.自定义SKU,fields:evaluate(r,inventory[normalizeSku(r.自定义SKU)]??[],records)}));
 await fs.writeFile(`work/${stamp}.json`,JSON.stringify({queriedAt:new Date().toISOString(),dry,records,inventory,plan},null,2));
 let updated=0,skipped=0;
 if(!dry){
  for(let i=0;i<plan.length;i+=200){
   const current=list(),byId=new Map(current.map(r=>[r.record_id,r]));
   // 库存占用依赖全表，任何新增/删除/业务变化均中止剩余批次。
   const expected=new Map(records.map(r=>[r.record_id,r]));
   if(current.length!==records.length||current.some(r=>!sameInputs(expected.get(r.record_id)??{},r))){skipped+=plan.length-i;await log('SKIP concurrent table change; retry next run');break;}
   const update_records={};for(const item of plan.slice(i,i+200)){if(!sameInputs(expected.get(item.record_id),byId.get(item.record_id))){skipped++;continue;}update_records[item.record_id]=item.fields;}
   const payload=`work/update-${stamp}.json`;await fs.writeFile(payload,JSON.stringify({update_records}));
   const result=lark('+record-batch-update',['--json','@'+payload]);if(result.ignored_fields?.length||result.record_not_found?.length)throw Error('写入存在忽略字段或记录消失');
   const after=new Map(list().map(r=>[r.record_id,r]));
   for(const [id,fields]of Object.entries(update_records)){const actual=after.get(id);if(!actual)throw Error('验证记录消失');for(const[k,v]of Object.entries(fields))if((scalar(actual[k])??null)!==v)throw Error('读回验证失败：'+k);Object.assign(records.find(r=>r.record_id===id),actual);updated++;}
  }
 }
 await log(`RESULT normal=${plan.filter(x=>x.fields.状态==='待处理').length} abnormal=${plan.filter(x=>x.fields.状态==='待确认').length} updated=${updated} skipped=${skipped}`);
 }
 await log('SUCCESS');
}catch(error){await log('FAILED '+(error.code==='EEXIST'?'已有运行锁；请确认无进程后移除 work/allocation.lock':String(error.message).split('\n')[0]));process.exitCode=1;}
finally{if(lock){await lock.close();await fs.unlink('work/allocation.lock');}}
