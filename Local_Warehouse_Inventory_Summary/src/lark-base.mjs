import { spawnSync } from "node:child_process";
import { writeFileSync, unlinkSync } from "node:fs";
import { randomUUID } from "node:crypto";
import path from "node:path";
import { makeInventoryRecordKey } from "./inventory-sync.mjs";

const LARK_CLI_SCRIPT = path.join(process.env.APPDATA ?? "", "npm", "node_modules", "@larksuite", "cli", "scripts", "run.js");
export function buildLarkArgs(args) {
  return [...args, "--as", "bot", "--format", "json"];
}

export function baseCellText(value) {
  if (value == null) return "";
  if (Array.isArray(value)) return value.map(baseCellText).join("");
  if (typeof value === "object") return baseCellText(value.text ?? value.name ?? value.value ?? "");
  return String(value);
}

function runLark(args, payload) {
  let payloadFile;
  const finalArgs = buildLarkArgs(args);
  try {
    if (payload !== undefined) {
      payloadFile = path.join("work", `lark-${randomUUID()}.json`);
      writeFileSync(payloadFile, JSON.stringify(payload), "utf8");
      finalArgs.push("--json", `@${payloadFile.replaceAll("\\", "/")}`);
    }
    const result = spawnSync(process.execPath, [LARK_CLI_SCRIPT, ...finalArgs], {
      cwd: process.cwd(), encoding: "utf8", shell: false,
      env: { ...process.env, LARKSUITE_CLI_NO_UPDATE_NOTIFIER: "1", LARKSUITE_CLI_NO_SKILLS_NOTIFIER: "1" },
    });
    if (result.status !== 0) throw new Error(`飞书命令失败：${result.stderr || result.stdout || result.error?.message}`);
    const envelope = JSON.parse(result.stdout);
    if (!envelope.ok) throw new Error(`飞书请求失败：${envelope.error?.message ?? "unknown"}`);
    return envelope.data;
  } finally {
    if (payloadFile) try { unlinkSync(payloadFile); } catch {}
  }
}

const chunks = (items, size = 200) => Array.from({ length: Math.ceil(items.length / size) }, (_, index) => items.slice(index * size, (index + 1) * size));

export function listManagedRecords({ baseToken, tableId }) {
  const records = [];
  for (let offset = 0; ; offset += 200) {
    const data = runLark(["base", "+record-list", "--base-token", baseToken, "--table-id", tableId, "--limit", "200", "--offset", String(offset)]);
    const childSkuIndex = data.fields.indexOf("子自定义SKU");
    const combinationSkuIndex = data.fields.indexOf("组合自定义SKU");
    if (childSkuIndex < 0 || combinationSkuIndex < 0) throw new Error("飞书表缺少联合主键字段：子自定义SKU / 组合自定义SKU");
    for (let index = 0; index < data.data.length; index += 1) {
      const row = data.data[index];
      const childCustomSku = baseCellText(row[childSkuIndex]).trim();
      const combinationCustomSku = baseCellText(row[combinationSkuIndex]).trim();
      if (!childCustomSku) continue;
      records.push({
        recordId: data.record_id_list[index],
        key: makeInventoryRecordKey(childCustomSku, combinationCustomSku),
        fields: Object.fromEntries(data.fields.map((field, fieldIndex) => [field, row[fieldIndex]])),
      });
    }
    if (!data.has_more) break;
  }
  return records;
}

export function batchCreate({ baseToken, tableId, records }) {
  const created = [];
  for (const batch of chunks(records)) {
    const data = runLark(["base", "+record-batch-create", "--base-token", baseToken, "--table-id", tableId], { create_records: batch });
    const ids = data.record_id_list ?? data.records?.map((record) => record.record_id ?? record.id) ?? [];
    if (ids.length !== batch.length) throw new Error(`飞书批量创建回执数量不一致：提交 ${batch.length}，返回 ${ids.length}`);
    created.push(...ids);
  }
  return created;
}

export function batchUpdate({ baseToken, tableId, updates }) {
  for (const batch of chunks(updates)) {
    runLark(["base", "+record-batch-update", "--base-token", baseToken, "--table-id", tableId], {
      update_records: Object.fromEntries(batch.map(({ recordId, fields }) => [recordId, fields])),
    });
  }
}

export function batchDelete({ baseToken, tableId, recordIds }) {
  for (const batch of chunks(recordIds)) {
    runLark(["base", "+record-delete", "--base-token", baseToken, "--table-id", tableId, "--yes"], { record_id_list: batch });
  }
}
