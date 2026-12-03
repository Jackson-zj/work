import test from "node:test";
import assert from "node:assert/strict";

import {
  aggregateInventory,
  buildInventoryDrivenRecords,
  makeInventoryRecordKey,
  buildDesiredRecords,
  buildDesiredChildRecords,
  decodeCombinationFile,
  parseCombinationCsv,
  parseEnvText,
  planRecordSync,
  partitionRecordsBySkuPrefix,
  syncOperationOrder,
  shardDesiredRecords,
  toBaseFields,
} from "../src/inventory-sync.mjs";

test("inventory-driven records retain non-combination products and expand every matching combination", () => {
  const mappings = [
    { combinationSystemSku: "100", combinationCustomSku: "TY000001", childSystemSku: "201", childCustomSku: "PART-X", childName: "配件X", quantity: 2 },
    { combinationSystemSku: "101", combinationCustomSku: "TY000002", childSystemSku: "201", childCustomSku: "PART-X", childName: "配件X", quantity: 1 },
    { combinationSystemSku: "102", combinationCustomSku: "TY000003", childSystemSku: "202", childCustomSku: "MAPPING-ONLY", childName: "无库存配件", quantity: 3 },
  ];
  const inventory = new Map([
    ["PART-X", { GoodNum: 12, LockNum: 3, ProcessingNum: 2, HistoryInNum: 11, HistoryOutNum: 5, OutputNum: 5 }],
    ["WD000008", { GoodNum: 7, LockNum: 0, ProcessingNum: 1, HistoryInNum: 9, HistoryOutNum: 2, OutputNum: 1 }],
  ]);

  const records = buildInventoryDrivenRecords(mappings, inventory, "2026-09-18 12:00:00");

  assert.deepEqual(records.map((record) => [record.childCustomSku, record.combinationCustomSku, record.quantity]), [
    ["PART-X", "TY000001", 2],
    ["PART-X", "TY000002", 1],
    ["WD000008", "WD000008", 1],
  ]);
  assert.equal(records.find((record) => record.childCustomSku === "WD000008").GoodNum, 7);
  assert.ok(records.every((record) => record.childCustomSku !== "MAPPING-ONLY"));
});

test("inventory-driven records deduplicate identical child and combination relationships", () => {
  const mapping = { combinationSystemSku: "100", combinationCustomSku: "TY000001", childSystemSku: "201", childCustomSku: "PART-X", childName: "配件X", quantity: 2 };
  const inventory = new Map([["PART-X", { GoodNum: 1 }]]);

  const records = buildInventoryDrivenRecords([mapping, mapping], inventory, "2026-09-18 12:00:00");

  assert.equal(records.length, 1);
});

test("inventory record key is the child and combination SKU joint key", () => {
  assert.equal(makeInventoryRecordKey("PART-X", "TY000001"), '["PART-X","TY000001"]');
  assert.equal(makeInventoryRecordKey("WD000008", ""), '["WD000008",""]');
});

test("records are partitioned by combination SKU, not child SKU", () => {
  const records = [
    ["BC1", "TY1"], ["WD1", "COS1"], ["BC2", "CL1"],
    ["TY2", "AT1"], ["BC3", "ART1"], ["TY3", "LT1"],
    ["BC4", "WD1"], ["WD2", "PD1"], ["BC5", "PT1"],
    ["TY4", "BC6"],
  ].map(([childCustomSku, combinationCustomSku]) => ({ childCustomSku, combinationCustomSku }));

  const partitions = partitionRecordsBySkuPrefix(records);

  assert.deepEqual(Object.fromEntries(Object.entries(partitions).map(([name, rows]) => [name, rows.map((row) => row.childCustomSku)])), {
    TY: ["BC1"],
    "COS-CL": ["WD1", "BC2"],
    "AT-ART": ["TY2", "BC3"],
    "LT-WD": ["TY3", "BC4"],
    "PD-PT": ["WD2", "BC5"],
    "其他": ["TY4"],
  });
});

test("base fields omit the internal composite key", () => {
  const fields = toBaseFields({
    key: '["PART-X","TY000001"]', childCustomSku: "PART-X", combinationCustomSku: "TY000001",
    childName: "配件X", quantity: 2, GoodNum: 1, LockNum: 0, ProcessingNum: 0,
    HistoryInNum: 1, HistoryOutNum: 0, OutputNum: 0, syncedAt: "2026-09-18 12:00:00",
  });

  assert.equal("同步键" in fields, false);
});

test("parseEnvText reads quoted secrets and ignores comments", () => {
  assert.deepEqual(parseEnvText('# local\nSAIHE_CLIENT_ID="client=id"\nSAIHE_CLIENT_SECRET=secret/value+\n'), {
    SAIHE_CLIENT_ID: "client=id",
    SAIHE_CLIENT_SECRET: "secret/value+",
  });
});

test("buildDesiredChildRecords emits only child rows with combination SKU retained", () => {
  const mappings = [
    { combinationSystemSku: "100", combinationCustomSku: "KIT-A", childSystemSku: "201", childCustomSku: "PART-X", childName: "配件X", quantity: 2 },
    { combinationSystemSku: "100", combinationCustomSku: "KIT-A", childSystemSku: "202", childCustomSku: "PART-Y", childName: "配件Y", quantity: 1 },
  ];
  const records = buildDesiredChildRecords(mappings, new Map(), "2026-09-18 12:00:00");
  assert.equal(records.length, 2);
  assert.ok(records.every((record) => record.kind === "子SKU" && record.combinationCustomSku === "KIT-A"));
  assert.deepEqual(records.map((record) => record.key), ["C:KIT-A:PART-X", "C:KIT-A:PART-Y"]);
});

test("shardDesiredRecords never splits children of the same combination across shards", () => {
  const records = [
    { key: "C:KIT-A:X", kind: "子SKU", parentKey: "P:KIT-A" },
    { key: "C:KIT-A:Y", kind: "子SKU", parentKey: "P:KIT-A" },
    { key: "C:KIT-B:Z", kind: "子SKU", parentKey: "P:KIT-B" },
  ];
  const shards = shardDesiredRecords(records, 2);
  const locations = shards.flatMap((shard, index) => shard.filter((record) => record.parentKey === "P:KIT-A").map(() => index));
  assert.equal(new Set(locations).size, 1);
});

test("decodeCombinationFile reads UTF-16LE BOM exports", () => {
  const body = "组合系统SKU\t组合自定义SKU\n100\tKIT-A\n";
  const encoded = Buffer.concat([Buffer.from([0xff, 0xfe]), Buffer.from(body, "utf16le")]);
  assert.equal(decodeCombinationFile(encoded), body);
});

test("shardDesiredRecords keeps every parent with its children and assigns parents stably", () => {
  const desired = [
    { key: "P:A", kind: "组合SKU", parentKey: null },
    { key: "C:A:1", kind: "子SKU", parentKey: "P:A" },
    { key: "C:A:2", kind: "子SKU", parentKey: "P:A" },
    { key: "P:B", kind: "组合SKU", parentKey: null },
    { key: "C:B:1", kind: "子SKU", parentKey: "P:B" },
    { key: "P:C", kind: "组合SKU", parentKey: null },
    { key: "C:C:1", kind: "子SKU", parentKey: "P:C" },
  ];

  const shards = shardDesiredRecords(desired, 2);
  assert.equal(shards.flat().length, desired.length);
  assert.ok(shards.every((shard) => shard.every((record) => record.kind === "组合SKU" || shard.some((parent) => parent.key === record.parentKey))));
  const assignment = new Map(shards.flatMap((shard, index) => shard.filter((record) => record.kind === "组合SKU").map((record) => [record.key, index])));
  const withNewParent = shardDesiredRecords([...desired, { key: "P:D", kind: "组合SKU", parentKey: null }], 2);
  const nextAssignment = new Map(withNewParent.flatMap((shard, index) => shard.filter((record) => record.kind === "组合SKU").map((record) => [record.key, index])));
  assert.equal(nextAssignment.get("P:A"), assignment.get("P:A"));
  assert.equal(nextAssignment.get("P:B"), assignment.get("P:B"));
  assert.equal(nextAssignment.get("P:C"), assignment.get("P:C"));
});

test("parseCombinationCsv preserves a child used by multiple combinations and numeric quantity", () => {
  const csv = [
    "组合系统SKU\t组合自定义SKU\t子系统SKU\t子自定义SKU\t子SKU产品名称\tSkuNum",
    "100\tKIT-A\t201\tPART-X\t配件X\t2",
    "101\tKIT-B\t201\tPART-X\t配件X\t1",
  ].join("\n");

  assert.deepEqual(parseCombinationCsv(csv), [
    { combinationSystemSku: "100", combinationCustomSku: "KIT-A", childSystemSku: "201", childCustomSku: "PART-X", childName: "配件X", quantity: 2 },
    { combinationSystemSku: "101", combinationCustomSku: "KIT-B", childSystemSku: "201", childCustomSku: "PART-X", childName: "配件X", quantity: 1 },
  ]);
});

test("aggregateInventory sums uppercase API inventory fields by custom SKU", () => {
  const rows = [
    { ClientSKU: "PART-X", GoodNum: 5, LockNum: 1, ProcessingNum: 2, HistoryInNum: 10, HistoryOutNum: 3, OutputNum: 4 },
    { ClientSKU: "PART-X", GoodNum: 7, LockNum: 2, ProcessingNum: 0, HistoryInNum: 1, HistoryOutNum: 2, OutputNum: 1 },
  ];

  assert.deepEqual(aggregateInventory(rows).get("PART-X"), {
    GoodNum: 12, LockNum: 3, ProcessingNum: 2, HistoryInNum: 11, HistoryOutNum: 5, OutputNum: 5,
  });
});

test("buildDesiredRecords creates one parent plus children with missing inventory defaulting to zero", () => {
  const mappings = [
    { combinationSystemSku: "100", combinationCustomSku: "KIT-A", childSystemSku: "201", childCustomSku: "PART-X", childName: "配件X", quantity: 2 },
    { combinationSystemSku: "100", combinationCustomSku: "KIT-A", childSystemSku: "202", childCustomSku: "PART-Y", childName: "配件Y", quantity: 1 },
  ];
  const inventory = new Map([["PART-X", { GoodNum: 12, LockNum: 3, ProcessingNum: 2, HistoryInNum: 11, HistoryOutNum: 5, OutputNum: 5 }]]);

  assert.deepEqual(buildDesiredRecords(mappings, inventory, "2026-09-18 12:00:00"), [
    { key: "P:KIT-A", kind: "组合SKU", title: "KIT-A", parentKey: null, combinationSystemSku: "100", combinationCustomSku: "KIT-A", childSystemSku: "", childCustomSku: "", childName: "", quantity: null, GoodNum: null, LockNum: null, ProcessingNum: null, HistoryInNum: null, HistoryOutNum: null, OutputNum: null, syncedAt: "2026-09-18 12:00:00" },
    { key: "C:KIT-A:PART-X", kind: "子SKU", title: "PART-X", parentKey: "P:KIT-A", combinationSystemSku: "100", combinationCustomSku: "KIT-A", childSystemSku: "201", childCustomSku: "PART-X", childName: "配件X", quantity: 2, GoodNum: 12, LockNum: 3, ProcessingNum: 2, HistoryInNum: 11, HistoryOutNum: 5, OutputNum: 5, syncedAt: "2026-09-18 12:00:00" },
    { key: "C:KIT-A:PART-Y", kind: "子SKU", title: "PART-Y", parentKey: "P:KIT-A", combinationSystemSku: "100", combinationCustomSku: "KIT-A", childSystemSku: "202", childCustomSku: "PART-Y", childName: "配件Y", quantity: 1, GoodNum: 0, LockNum: 0, ProcessingNum: 0, HistoryInNum: 0, HistoryOutNum: 0, OutputNum: 0, syncedAt: "2026-09-18 12:00:00" },
  ]);
});

test("planRecordSync is idempotent and marks obsolete managed records for deletion", () => {
  const desired = [
    { key: "P:KIT-A", kind: "组合SKU", title: "KIT-A", parentKey: null },
    { key: "C:KIT-A:PART-X", kind: "子SKU", title: "PART-X", parentKey: "P:KIT-A" },
  ];
  const existing = [
    { recordId: "rec-parent", key: "P:KIT-A", parentIds: [] },
    { recordId: "rec-old", key: "C:KIT-A:OLD", parentIds: ["rec-parent"] },
  ];

  assert.deepEqual(planRecordSync(desired, existing), {
    createParents: [],
    updateParents: [{ recordId: "rec-parent", record: desired[0] }],
    createChildren: [desired[1]],
    updateChildren: [],
    unchangedRecords: [],
    deleteRecordIds: ["rec-old"],
  });
});

test("planRecordSync skips a record when only its synchronization time differs", () => {
  const desired = [{
    key: "C:KIT-A:PART-X", kind: "子SKU", combinationSystemSku: "100", combinationCustomSku: "KIT-A",
    childSystemSku: "201", childCustomSku: "PART-X", childName: "配件X", quantity: 2,
    GoodNum: 12, LockNum: 3, ProcessingNum: 2, HistoryInNum: 11, HistoryOutNum: 5, OutputNum: 5,
    syncedAt: "2026-09-18 12:00:00",
  }];
  const existing = [{
    recordId: "rec-child", key: "C:KIT-A:PART-X",
    fields: { ...toBaseFields(desired[0]), "同步时间": "2026-09-17 12:00:00" },
  }];

  const plan = planRecordSync(desired, existing);
  assert.deepEqual(plan.updateChildren, []);
  assert.deepEqual(plan.unchangedRecords, [{ recordId: "rec-child", record: desired[0] }]);
});

test("planRecordSync updates a record when a business field differs", () => {
  const desired = [{
    key: "C:KIT-A:PART-X", kind: "子SKU", combinationSystemSku: "100", combinationCustomSku: "KIT-A",
    childSystemSku: "201", childCustomSku: "PART-X", childName: "配件X", quantity: 2,
    GoodNum: 12, LockNum: 3, ProcessingNum: 2, HistoryInNum: 11, HistoryOutNum: 5, OutputNum: 5,
    syncedAt: "2026-09-18 12:00:00",
  }];
  const existing = [{
    recordId: "rec-child", key: "C:KIT-A:PART-X",
    fields: { ...toBaseFields(desired[0]), "可用库存": 11 },
  }];

  const plan = planRecordSync(desired, existing);
  assert.deepEqual(plan.updateChildren, [{ recordId: "rec-child", record: desired[0] }]);
  assert.deepEqual(plan.unchangedRecords, []);
});

test("planRecordSync deletes duplicate existing rows for the same joint key", () => {
  const desired = [{
    key: '["PART-X","TY000001"]', kind: "子SKU", combinationCustomSku: "TY000001",
    childCustomSku: "PART-X", childName: "配件X", quantity: 2,
    GoodNum: 1, LockNum: 0, ProcessingNum: 0, HistoryInNum: 1, HistoryOutNum: 0, OutputNum: 0,
    syncedAt: "2026-09-18 12:00:00",
  }];
  const fields = toBaseFields(desired[0]);
  const existing = [
    { recordId: "rec-keep", key: desired[0].key, fields },
    { recordId: "rec-duplicate", key: desired[0].key, fields },
  ];

  const plan = planRecordSync(desired, existing);

  assert.deepEqual(plan.deleteRecordIds, ["rec-duplicate"]);
  assert.equal(plan.unchangedRecords[0].recordId, "rec-keep");
});

test("sync operation order deletes stale rows before creating replacements", () => {
  const order = syncOperationOrder({
    updateParents: [{}], updateChildren: [{}], deleteRecordIds: ["old"],
    createParents: [{}], createChildren: [{}],
  });

  assert.deepEqual(order, ["updateParents", "updateChildren", "deleteRecordIds", "createParents", "createChildren"]);
});

test("toBaseFields omits the deleted system SKU fields from the current Base schema", () => {
  const child = {
    key: "C:KIT-A:PART-X", kind: "子SKU", title: "PART-X", parentKey: "P:KIT-A",
    combinationSystemSku: "100", combinationCustomSku: "KIT-A", childSystemSku: "201",
    childCustomSku: "PART-X", childName: "配件X", quantity: 2,
    GoodNum: 12, LockNum: 3, ProcessingNum: 2, HistoryInNum: 11, HistoryOutNum: 5, OutputNum: 5,
    syncedAt: "2026-09-18 12:00:00",
  };

  assert.deepEqual(toBaseFields(child), {
    "组合自定义SKU": "KIT-A", "子自定义SKU": "PART-X",
    "子SKU产品名称": "配件X", "每套用量": 2,
    "可用库存": 12, "锁定库存": 3, "采购中": 2, "历史入库": 11,
    "历史出库": 5, "7天出库": 5, "同步时间": "2026-09-18 12:00:00",
  });
});

test("planRecordSync ignores deleted system SKU fields when comparing records", () => {
  const desired = [{
    key: "C:KIT-A:PART-X", kind: "子SKU", combinationSystemSku: "100", combinationCustomSku: "KIT-A",
    childSystemSku: "201", childCustomSku: "PART-X", childName: "配件X", quantity: 2,
    GoodNum: 12, LockNum: 3, ProcessingNum: 2, HistoryInNum: 11, HistoryOutNum: 5, OutputNum: 5,
    syncedAt: "2026-09-18 12:00:00",
  }];
  const existing = [{
    recordId: "rec-child", key: "C:KIT-A:PART-X",
    fields: { ...toBaseFields(desired[0]), "组合系统SKU": "old", "子系统SKU": "old" },
  }];

  const plan = planRecordSync(desired, existing);
  assert.deepEqual(plan.updateChildren, []);
  assert.equal(plan.unchangedRecords.length, 1);
});
