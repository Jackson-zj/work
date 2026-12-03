export const scalar=v=>Array.isArray(v)?v[0]:v;
export const normalizeSku=v=>String(v??'').trim();
export const inputFields=['自定义SKU','调出仓库','调入仓库','调拨数量','状态','系统SKU','调出库位','调入库位','备注'];
export const candidate=r=>['已提交','待确认'].includes(scalar(r.状态));
export const sameInputs=(a,b)=>!!b&&inputFields.every(k=>JSON.stringify(a[k]??null)===JSON.stringify(b[k]??null));
export function decode(d){
 if(!Array.isArray(d.fields)||!Array.isArray(d.data)||!Array.isArray(d.record_id_list)||d.data.length!==d.record_id_list.length)throw Error('飞书记录结构不完整');
 return d.data.map((row,i)=>{if(row.length!==d.fields.length)throw Error('飞书列数不匹配');return {record_id:d.record_id_list[i],...Object.fromEntries(d.fields.map((k,j)=>[k,row[j]]))};});
}
export function evaluate(r,inventory,all){
 const sku=normalizeSku(r.自定义SKU);
 const rows=inventory.filter(x=>normalizeSku(x.ClientSKU)===sku),issues=[],f={};
 if(!sku)issues.push('自定义SKU缺失');
 if(!Number.isFinite(r.调拨数量)||r.调拨数量<=0)issues.push('调拨数量无效');
 const skus=[...new Set(rows.map(x=>String(x.SKU??'').trim()).filter(Boolean))];
 if(skus.length!==1||rows.some(x=>!String(x.SKU??'').trim()))issues.push('系统SKU缺失或不唯一');
 else if(r.系统SKU&&r.系统SKU!==skus[0])issues.push('系统SKU与库存冲突');else f.系统SKU=skus[0];
 const queriedPositions={};
 for(const [w,p]of [['调出仓库','调出库位'],['调入仓库','调入库位']]){
  const warehouse=scalar(r[w]),matches=rows.filter(x=>x.WareHouseName===warehouse);
  const positions=[...new Set(matches.map(x=>String(x.PositionCode??'').trim()).filter(Boolean))];
  if(!warehouse||!matches.length||!positions.length)issues.push(`${w}（${warehouse??'未填'}）库位缺失`);
  else if(positions.length!==1||matches.some(x=>!String(x.PositionCode??'').trim()))issues.push(`${w}库位不唯一或部分缺失`);
  else {
   queriedPositions[p]=positions[0];
   if(r[p]&&r[p]!==positions[0])issues.push(`${p}已填值${r[p]}与库存${positions[0]}冲突`);else f[p]=positions[0];
  }
 }
 if(queriedPositions.调出库位&&queriedPositions.调入库位&&queriedPositions.调出库位!==queriedPositions.调入库位)issues.push(`调入库位${queriedPositions.调入库位}与调出库位${queriedPositions.调出库位}不一致`);
 const sources=rows.filter(x=>x.WareHouseName===scalar(r.调出仓库));
 const demand=all.filter(x=>normalizeSku(x.自定义SKU)===sku&&scalar(x.调出仓库)===scalar(r.调出仓库)&&(candidate(x)||scalar(x.状态)==='待处理')).reduce((s,x)=>s+(Number(x.调拨数量)||0),0);
 if(sources.length&&(sources.some(x=>!Number.isFinite(Number(x.GoodNum)))||sources.reduce((s,x)=>s+Number(x.GoodNum),0)<demand))issues.push('来源仓良品库存不足或数量无效（含待处理申请占用）');
 const note=String(r.备注??'').split(/\r?\n/).filter(line=>!line.startsWith('[库存核验] ')).join('\n');
 f.备注=[note,issues.length?'[库存核验] '+issues.join('；'):''].filter(Boolean).join('\n')||null;
 f.状态=issues.length?'待确认':'待处理';return f;
}
