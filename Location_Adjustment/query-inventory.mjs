import fs from 'node:fs/promises';
import {getSaiheToken,fetchInventory} from 'file:///D:/workspace/Local_Warehouse_Inventory_Summary/src/saihe.mjs';
import {parseEnvText} from 'file:///D:/workspace/Local_Warehouse_Inventory_Summary/src/inventory-sync.mjs';
const root='D:/workspace/Local_Warehouse_Inventory_Summary';
const env=parseEnvText(await fs.readFile(root+'/.env','utf8'));
const config=JSON.parse(await fs.readFile(root+'/config.json','utf8'));
const snapshot=JSON.parse((await fs.readFile('records-before.json','utf8')).replace(/^\uFEFF/,''));
if(snapshot.data.has_more) throw Error('Incomplete Base snapshot');
const records=snapshot.data.data.map((row,i)=>({record_id:snapshot.data.record_id_list[i],...Object.fromEntries(snapshot.data.fields.map((f,j)=>[f,row[j]]))}));
const token=await getSaiheToken({customerId:config.saihe.customerId,clientId:env.SAIHE_CLIENT_ID,clientSecret:env.SAIHE_CLIENT_SECRET});
const results={};
for(const sku of new Set(records.map(r=>r['自定义SKU']).filter(Boolean))){
 results[sku]=await fetchInventory({customerId:config.saihe.customerId,warehouseIds:config.saihe.warehouseIds,token,requestOptions:{fetchFn:(url,opts)=>{const body=JSON.parse(opts.body);body.input.clientSKU=sku;return fetch(url,{...opts,body:JSON.stringify(body)});}}});
 console.log(sku,JSON.stringify(results[sku]));
}
await fs.writeFile('inventory-query.json',JSON.stringify({queriedAt:new Date().toISOString(),records,results},null,2));
