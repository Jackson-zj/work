const INVENTORY_FIELDS = ["GoodNum", "LockNum", "ProcessingNum", "HistoryInNum", "HistoryOutNum", "OutputNum"];

const asNumber = (value) => {
  const parsed = Number(value ?? 0);
  return Number.isFinite(parsed) ? parsed : 0;
};

export function decodeCombinationFile(bytes) {
  const buffer = Buffer.from(bytes);
  if (buffer[0] === 0xff && buffer[1] === 0xfe) return buffer.subarray(2).toString("utf16le");
  if (buffer[0] === 0xfe && buffer[1] === 0xff) {
    const swapped = Buffer.from(buffer.subarray(2));
    for (let index = 0; index + 1 < swapped.length; index += 2) [swapped[index], swapped[index + 1]] = [swapped[index + 1], swapped[index]];
    return swapped.toString("utf16le");
  }
  return buffer.toString("utf8").replace(/^\uFEFF/, "");
}

export function parseEnvText(text) {
  const values = {};
  for (const rawLine of String(text).split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#")) continue;
    const separator = line.indexOf("=");
    if (separator < 1) continue;
    const key = line.slice(0, separator).trim();
    let value = line.slice(separator + 1).trim();
    if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) {
      value = value.slice(1, -1);
    }
    values[key] = value;
  }
  return values;
}

function parseDelimitedLine(line, delimiter) {
  const cells = [];
  let cell = "";
  let quoted = false;
  for (let index = 0; index < line.length; index += 1) {
    const char = line[index];
    if (char === '"') {
      if (quoted && line[index + 1] === '"') {
        cell += '"';
        index += 1;
      } else {
        quoted = !quoted;
      }
    } else if (char === delimiter && !quoted) {
      cells.push(cell);
      cell = "";
    } else {
      cell += char;
    }
  }
  cells.push(cell);
  return cells;
}

export function parseCombinationCsv(text) {
  const lines = String(text).replace(/^\uFEFF/, "").split(/\r?\n/).filter((line) => line.trim());
  if (!lines.length) return [];
  const delimiter = lines[0].includes("\t") ? "\t" : ",";
  const headers = parseDelimitedLine(lines[0], delimiter).map((value) => value.trim());
  const required = ["组合系统SKU", "组合自定义SKU", "子系统SKU", "子自定义SKU", "子SKU产品名称", "SkuNum"];
  for (const name of required) {
    if (!headers.includes(name)) throw new Error(`组合 SKU 文件缺少字段：${name}`);
  }
  const index = Object.fromEntries(headers.map((name, position) => [name, position]));
  const rows = [];
  for (const line of lines.slice(1)) {
    const cells = parseDelimitedLine(line, delimiter);
    const combinationCustomSku = String(cells[index["组合自定义SKU"]] ?? "").trim();
    const childCustomSku = String(cells[index["子自定义SKU"]] ?? "").trim();
    if (!combinationCustomSku || !childCustomSku) continue;
    rows.push({
      combinationSystemSku: String(cells[index["组合系统SKU"]] ?? "").trim(),
      combinationCustomSku,
      childSystemSku: String(cells[index["子系统SKU"]] ?? "").trim(),
      childCustomSku,
      childName: String(cells[index["子SKU产品名称"]] ?? "").trim(),
      quantity: asNumber(cells[index.SkuNum]),
    });
  }
  return rows;
}

export function aggregateInventory(rows) {
  const byCustomSku = new Map();
  for (const row of rows) {
    const customSku = String(row.ClientSKU ?? "").trim();
    if (!customSku) continue;
    const totals = byCustomSku.get(customSku) ?? Object.fromEntries(INVENTORY_FIELDS.map((field) => [field, 0]));
    for (const field of INVENTORY_FIELDS) totals[field] += asNumber(row[field]);
    byCustomSku.set(customSku, totals);
  }
  return byCustomSku;
}

export function buildDesiredRecords(mappings, inventoryByCustomSku, syncedAt) {
  const groups = new Map();
  for (const mapping of mappings) {
    if (!groups.has(mapping.combinationCustomSku)) groups.set(mapping.combinationCustomSku, []);
    groups.get(mapping.combinationCustomSku).push(mapping);
  }
  const records = [];
  for (const [combinationCustomSku, children] of [...groups].sort(([a], [b]) => a.localeCompare(b, "zh-CN"))) {
    const first = children[0];
    const parentKey = `P:${combinationCustomSku}`;
    records.push({
      key: parentKey, kind: "组合SKU", title: combinationCustomSku, parentKey: null,
      combinationSystemSku: first.combinationSystemSku, combinationCustomSku,
      childSystemSku: "", childCustomSku: "", childName: "", quantity: null,
      ...Object.fromEntries(INVENTORY_FIELDS.map((field) => [field, null])), syncedAt,
    });
    const uniqueChildren = new Map();
    for (const child of children) uniqueChildren.set(child.childCustomSku, child);
    for (const child of [...uniqueChildren.values()].sort((a, b) => a.childCustomSku.localeCompare(b.childCustomSku, "zh-CN"))) {
      const totals = inventoryByCustomSku.get(child.childCustomSku) ?? Object.fromEntries(INVENTORY_FIELDS.map((field) => [field, 0]));
      records.push({
        key: `C:${combinationCustomSku}:${child.childCustomSku}`, kind: "子SKU", title: child.childCustomSku, parentKey,
        combinationSystemSku: child.combinationSystemSku, combinationCustomSku,
        childSystemSku: child.childSystemSku, childCustomSku: child.childCustomSku,
        childName: child.childName, quantity: child.quantity, ...totals, syncedAt,
      });
    }
  }
  return records;
}

export function buildDesiredChildRecords(mappings, inventoryByCustomSku, syncedAt) {
  return buildDesiredRecords(mappings, inventoryByCustomSku, syncedAt).filter((record) => record.kind === "子SKU");
}

export const makeInventoryRecordKey = (childCustomSku, combinationCustomSku) => JSON.stringify([
  String(childCustomSku ?? "").trim(),
  String(combinationCustomSku ?? "").trim(),
]);

export function buildInventoryDrivenRecords(mappings, inventoryByCustomSku, syncedAt) {
  const mappingsByChild = new Map();
  for (const mapping of mappings) {
    if (!mappingsByChild.has(mapping.childCustomSku)) mappingsByChild.set(mapping.childCustomSku, new Map());
    const byCombination = mappingsByChild.get(mapping.childCustomSku);
    if (!byCombination.has(mapping.combinationCustomSku)) byCombination.set(mapping.combinationCustomSku, mapping);
  }

  const records = [];
  for (const [childCustomSku, totals] of [...inventoryByCustomSku].sort(([a], [b]) => a.localeCompare(b, "zh-CN"))) {
    const matches = mappingsByChild.get(childCustomSku);
    const relationships = matches?.size
      ? [...matches.values()].sort((a, b) => a.combinationCustomSku.localeCompare(b.combinationCustomSku, "zh-CN"))
      : [{ combinationSystemSku: "", combinationCustomSku: childCustomSku, childSystemSku: "", childCustomSku, childName: "", quantity: 1 }];
    for (const relationship of relationships) {
      records.push({
        key: makeInventoryRecordKey(childCustomSku, relationship.combinationCustomSku),
        kind: "子SKU",
        title: childCustomSku,
        parentKey: null,
        combinationSystemSku: relationship.combinationSystemSku,
        combinationCustomSku: relationship.combinationCustomSku,
        childSystemSku: relationship.childSystemSku,
        childCustomSku,
        childName: relationship.childName,
        quantity: relationship.quantity,
        ...Object.fromEntries(INVENTORY_FIELDS.map((field) => [field, asNumber(totals[field])])),
        syncedAt,
      });
    }
  }
  return records;
}

export function partitionRecordsBySkuPrefix(records) {
  const partitions = { TY: [], "COS-CL": [], "AT-ART": [], "LT-WD": [], "PD-PT": [], "其他": [] };
  for (const record of records) {
    const sku = String(record.combinationCustomSku ?? "").trim().toUpperCase();
    const partition = sku.startsWith("TY") ? "TY"
      : (sku.startsWith("COS") || sku.startsWith("CL")) ? "COS-CL"
        : (sku.startsWith("AT") || sku.startsWith("ART")) ? "AT-ART"
          : (sku.startsWith("LT") || sku.startsWith("WD")) ? "LT-WD"
            : (sku.startsWith("PD") || sku.startsWith("PT")) ? "PD-PT"
              : "其他";
    partitions[partition].push(record);
  }
  return partitions;
}

const TEXT_COMPARISON_FIELDS = ["子自定义SKU", "组合自定义SKU", "子SKU产品名称"];
const NUMBER_COMPARISON_FIELDS = ["每套用量", "可用库存", "锁定库存", "采购中", "历史入库", "历史出库", "7天出库"];

function businessFieldsMatch(record, existingFields) {
  if (!existingFields) return false;
  const desiredFields = toBaseFields(record);
  return TEXT_COMPARISON_FIELDS.every((field) => String(existingFields[field] ?? "") === String(desiredFields[field] ?? ""))
    && NUMBER_COMPARISON_FIELDS.every((field) => asNumber(existingFields[field]) === asNumber(desiredFields[field]));
}

export function planRecordSync(desired, existing) {
  const existingByKey = new Map();
  const duplicateRecordIds = [];
  for (const record of existing) {
    if (existingByKey.has(record.key)) duplicateRecordIds.push(record.recordId);
    else existingByKey.set(record.key, record);
  }
  const desiredKeys = new Set(desired.map((record) => record.key));
  const plan = { createParents: [], updateParents: [], createChildren: [], updateChildren: [], unchangedRecords: [], deleteRecordIds: [...duplicateRecordIds] };
  for (const record of desired) {
    const found = existingByKey.get(record.key);
    if (found && businessFieldsMatch(record, found.fields)) {
      plan.unchangedRecords.push({ recordId: found.recordId, record });
      continue;
    }
    const target = record.kind === "组合SKU"
      ? (found ? plan.updateParents : plan.createParents)
      : (found ? plan.updateChildren : plan.createChildren);
    target.push(found ? { recordId: found.recordId, record } : record);
  }
  for (const record of existing) {
    if (record.key && !desiredKeys.has(record.key) && !plan.deleteRecordIds.includes(record.recordId)) plan.deleteRecordIds.push(record.recordId);
  }
  return plan;
}

export function syncOperationOrder(plan) {
  return ["updateParents", "updateChildren", "deleteRecordIds", "createParents", "createChildren"]
    .filter((name) => plan[name]?.length);
}

export function toBaseFields(record) {
  return {
    "子自定义SKU": record.childCustomSku,
    "组合自定义SKU": record.combinationCustomSku,
    "子SKU产品名称": record.childName,
    "每套用量": record.quantity,
    "可用库存": record.GoodNum,
    "锁定库存": record.LockNum,
    "采购中": record.ProcessingNum,
    "历史入库": record.HistoryInNum,
    "历史出库": record.HistoryOutNum,
    "7天出库": record.OutputNum,
    "同步时间": record.syncedAt,
  };
}

export function shardDesiredRecords(records, shardCount) {
  if (!Number.isInteger(shardCount) || shardCount < 1) throw new Error("shardCount 必须是正整数");
  const byParent = new Map();
  for (const record of records) {
    const parentKey = record.kind === "组合SKU" ? record.key : record.parentKey;
    if (!byParent.has(parentKey)) byParent.set(parentKey, []);
    byParent.get(parentKey).push(record);
  }
  const shards = Array.from({ length: shardCount }, () => []);
  for (const [parentKey, group] of byParent) {
    let hash = 2166136261;
    for (let index = 0; index < parentKey.length; index += 1) {
      hash ^= parentKey.charCodeAt(index);
      hash = Math.imul(hash, 16777619);
    }
    shards[(hash >>> 0) % shardCount].push(...group);
  }
  return shards;
}

export { INVENTORY_FIELDS };
