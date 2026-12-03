# 飞书 Base 记录批量写入 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将 Base 新增和更新改为每批最多 200 条的批量请求。

**Architecture:** `LarkCli.apply_changes()` 继续负责预校验和执行顺序，内部把新增转换成 `fields + rows`，把更新转换成 `update_records`，并按 200 条串行分批。删除保持现状。

**Tech Stack:** Python 3.11、pytest、lark-cli Base shortcuts。

## Global Constraints

- 批次顺序固定为新增、更新、删除；任一批失败立即停止。
- 单批最多 200 条，不并发。
- 运营映射缺失时零写入。
- 保持现有 `_fields()` 的人员、数字、日期和可选处理时间语义。
- 保留用户未提交的 `config.example.yaml` 修改。

---

### Task 1: 批量创建与更新

**Files:**
- Modify: `src/arrival_notification/lark_cli.py:198-217`
- Test: `tests/test_feishu.py:160-205`

**Interfaces:**
- Consumes: `ChangeSet.create/update/delete`、`_fields(row, operator_open_ids) -> dict`
- Produces: `apply_changes()` 使用 `+record-batch-create` 和 `+record-batch-update`

- [ ] **Step 1: 写失败测试**

将现有 apply 测试改为断言：

```python
create_payload = json.loads(batch_create_call[batch_create_call.index("--json") + 1])
assert create_payload["fields"] == [
    "系统订单号", "订单备注", "可组合数量", "运营",
    "建单时间", "修改时间", "处理状态", "备注", "处理时间",
]
assert create_payload["rows"][0][-1] is None

update_payload = json.loads(batch_update_call[batch_update_call.index("--json") + 1])
assert update_payload == {"update_records": {
    "rec_keep": LarkCli._fields(update, {"A": "ou_a"}),
}}
assert not any("+record-upsert" in call for call in calls)
```

新增测试构造 201 条 create 和 201 条 update，断言各产生两批且大小为 `[200, 1]`；再用 runner 在首个新增批次抛出 `LarkCliError`，断言没有更新或删除调用。保留现有“映射缺失时 calls == []”测试。

- [ ] **Step 2: 验证测试失败**

Run: `pytest tests/test_feishu.py -q`
Expected: FAIL，当前仍调用逐条 `+record-upsert`。

- [ ] **Step 3: 实现最小批量逻辑**

```python
_BATCH_SIZE = 200
_CREATE_FIELDS = (
    "系统订单号", "订单备注", "可组合数量", "运营",
    "建单时间", "修改时间", "处理状态", "备注", "处理时间",
)

@staticmethod
def _batches(rows, size=_BATCH_SIZE):
    for start in range(0, len(rows), size):
        yield rows[start:start + size]
```

在预校验之后：

```python
for batch in self._batches(changes.create):
    mappings = [self._fields(row, operator_open_ids) for row in batch]
    payload = {
        "fields": list(_CREATE_FIELDS),
        "rows": [[fields.get(name) for name in _CREATE_FIELDS] for fields in mappings],
    }
    self.run(["base", "+record-batch-create", *common,
              "--json", json.dumps(payload, ensure_ascii=False)])

for batch in self._batches(changes.update):
    payload = {"update_records": {
        row.record_id: self._fields(row, operator_open_ids) for row in batch
    }}
    self.run(["base", "+record-batch-update", *common,
              "--json", json.dumps(payload, ensure_ascii=False)])
```

删除代码保持在两个循环之后。

- [ ] **Step 4: 验证通过**

Run: `pytest tests/test_feishu.py -q`
Expected: PASS。

Run: `pytest -q`
Expected: 全量 PASS。

Run: `git diff --check`
Expected: 无输出。

- [ ] **Step 5: 提交**

```bash
git add src/arrival_notification/lark_cli.py tests/test_feishu.py
git commit -m "feat: batch lark base record writes"
```
