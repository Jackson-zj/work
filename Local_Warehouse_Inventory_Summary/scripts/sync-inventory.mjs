import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { aggregateInventory, buildInventoryDrivenRecords, decodeCombinationFile, parseCombinationCsv, parseEnvText, partitionRecordsBySkuPrefix, planRecordSync, syncOperationOrder, toBaseFields } from "../src/inventory-sync.mjs";
import { fetchInventory, getSaiheToken } from "../src/saihe.mjs";
import { batchCreate, batchDelete, batchUpdate, listManagedRecords } from "../src/lark-base.mjs";

const PROJECT_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
process.chdir(PROJECT_ROOT);
await fs.mkdir("work", { recursive: true });
await fs.mkdir("logs", { recursive: true });

const config = JSON.parse(await fs.readFile("config.json", "utf8"));
try {
  const localEnv = parseEnvText(await fs.readFile(".env", "utf8"));
  for (const [key, value] of Object.entries(localEnv)) if (!process.env[key]) process.env[key] = value;
} catch (error) {
  if (error.code !== "ENOENT") throw error;
}
const [clientId, clientSecret] = [process.env.SAIHE_CLIENT_ID, process.env.SAIHE_CLIENT_SECRET];

const formatShanghai = (date) => new Intl.DateTimeFormat("sv-SE", {
  timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
}).format(date).replace("T", " ");

const startedAt = new Date();
const csv = decodeCombinationFile(await fs.readFile(config.combinationCsv));
const mappings = parseCombinationCsv(csv);
const inventoryArgIndex = process.argv.indexOf("--inventory-json");
let inventoryRows;
if (inventoryArgIndex >= 0) {
  const cached = JSON.parse(await fs.readFile(process.argv[inventoryArgIndex + 1], "utf8"));
  inventoryRows = cached.rows;
} else {
  if (!clientId || !clientSecret) throw new Error("缺少 SAIHE_CLIENT_ID / SAIHE_CLIENT_SECRET 环境变量");
  const token = await getSaiheToken({ customerId: config.saihe.customerId, clientId, clientSecret });
  inventoryRows = await fetchInventory({ customerId: config.saihe.customerId, warehouseIds: config.saihe.warehouseIds, token });
}
const desired = buildInventoryDrivenRecords(mappings, aggregateInventory(inventoryRows), formatShanghai(startedAt));
const partitions = partitionRecordsBySkuPrefix(desired);
const shardResults = [];
for (const table of config.lark.tables) {
  const records = partitions[table.partition];
  if (!records) throw new Error(`未知库存分表：${table.partition}`);
  const target = { baseToken: config.lark.baseToken, tableId: table.tableId };
  const existing = listManagedRecords(target);
  const plan = planRecordSync(records, existing);
  for (const operation of syncOperationOrder(plan)) {
    if (operation === "updateParents" || operation === "updateChildren") {
      batchUpdate({ ...target, updates: plan[operation].map(({ recordId, record }) => ({ recordId, fields: toBaseFields(record) })) });
    } else if (operation === "deleteRecordIds") {
      batchDelete({ ...target, recordIds: plan.deleteRecordIds });
    } else {
      batchCreate({ ...target, records: plan[operation].map((record) => toBaseFields(record)) });
    }
  }
  shardResults.push({
    partition: table.partition, tableId: table.tableId, scanned: existing.length, records: records.length,
    created: plan.createParents.length + plan.createChildren.length,
    updated: plan.updateParents.length + plan.updateChildren.length,
    unchanged: plan.unchangedRecords.length,
    deleted: plan.deleteRecordIds.length,
  });
}

const result = {
  startedAt: startedAt.toISOString(), mappingRows: mappings.length, inventoryRows: inventoryRows.length,
  desiredRecords: desired.length, shards: shardResults,
};
await fs.writeFile(path.join("logs", "last-run.json"), JSON.stringify(result, null, 2), "utf8");
console.log(JSON.stringify(result));
