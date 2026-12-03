import fs from 'node:fs/promises';
const {records,results}=JSON.parse(await fs.readFile('inventory-query.json','utf8'));
const update_records={};const report=[];
const scalar=v=>Array.isArray(v)?v[0]:v;
for(const r of records){
 const rows=results[r['自定义SKU']].filter(x=>x.ClientSKU===r['自定义SKU']);
 const issues=[];const fields={};
 const skus=[...new Set(rows.map(x=>String(x.SKU??'').trim()).filter(Boolean))];
 if(skus.length===1){if(r['系统SKU']&&r['系统SKU']!==skus[0])issues.push('系统SKU与库存冲突');else fields['系统SKU']=skus[0];}else issues.push('系统SKU缺失或不唯一');
 for(const [warehouse,position] of [['调出仓库','调出库位'],['调入仓库','调入库位']]){
  const matches=rows.filter(x=>x.WareHouseName===scalar(r[warehouse]));
  const positions=[...new Set(matches.map(x=>String(x.PositionCode??'').trim()).filter(Boolean))];
  if(!matches.length||!positions.length)issues.push(`${warehouse}（${scalar(r[warehouse])}）库位缺失`);
  else if(positions.length!==1||matches.some(x=>!String(x.PositionCode??'').trim()))issues.push(`${warehouse}库位不唯一或部分缺失：${positions.join('、')}`);
  else if(r[position]&&r[position]!==positions[0])issues.push(`${position}已填值${r[position]}与库存${positions[0]}冲突`);
  else fields[position]=positions[0];
 }
 const source=rows.filter(x=>x.WareHouseName===scalar(r['调出仓库']));
 const requested=records.filter(x=>x['自定义SKU']===r['自定义SKU']&&scalar(x['调出仓库'])===scalar(r['调出仓库'])).reduce((s,x)=>s+Number(x['调拨数量']||0),0);
 if(source.length&&source.reduce((s,x)=>s+Number(x.GoodNum||0),0)<requested)issues.push('同SKU调出申请合计超过来源仓良品库存');
 fields['状态']=issues.length?'待确认':'待处理';
 if(issues.length)fields['备注']=[r['备注'],`库存核验：${issues.join('；')}`].filter(Boolean).join('\n');
 update_records[r.record_id]=fields;report.push({ID:r.ID,sku:r['自定义SKU'],...fields});
}
await fs.writeFile('update-records.json',JSON.stringify({update_records},null,2));
await fs.writeFile('update-report.json',JSON.stringify(report,null,2));
console.log(JSON.stringify(report,null,2));
