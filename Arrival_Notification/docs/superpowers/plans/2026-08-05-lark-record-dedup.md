# 飞书记录解析与订单去重 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 正确还原飞书列式记录，准确统计待处理订单，并在每次运行时删除相同系统订单号的多余副本。

**Architecture:** `LarkCli` 在外部边界把列式或对象式响应统一转换为 `BaseRecord`。`reconcile.py` 负责纯内存的稳定去重规划和删除集合合并，`cli.py` 编排去重、业务变更与聚合日志。

**Tech Stack:** Python 3.11、pytest、lark-cli、多维表格

## Global Constraints

- 每次运行检查重复，但仅在发现重复时删除。
- 保留优先级为：已处理、有备注、接口返回顺序第一条。
- 空订单号不参与去重。
- 不记录订单号、record_id、运营姓名或备注内容。
- 继续兼容原对象数组响应。

---

### Task 1: 解析飞书列式响应

**Files:**
- Modify: `src/arrival_notification/lark_cli.py`
- Modify: `tests/test_feishu.py`

**Interfaces:**
- Produces: `LarkCli._record_rows(data: dict) -> list[dict]`
- Consumes: 列式 `fields/data/record_id_list` 或对象式 `records/items`

- [ ] **Step 1: 写列式还原和分页失败测试**

构造第一页 `fields=["系统订单号", "处理状态", "备注"]`、`data=[["A", "待处理", "note"]]`、`record_id_list=["rec_a"]`、`has_more=True`；第二页返回订单 B 且 `has_more=False`。断言 `list_records()` 返回两个 `BaseRecord`，记录 ID、订单号、状态和备注正确，第二次请求 offset 为 1。

- [ ] **Step 2: 写结构校验失败测试**

分别构造行数与 record ID 数量不一致、行列数与 fields 不一致的响应，断言抛出 `LarkCliError("invalid columnar record response")`，而不是返回空列表。

- [ ] **Step 3: 运行测试确认当前实现返回空表**

Run: `$env:PYTHONPATH='src'; python -m pytest tests/test_feishu.py -q`

Expected: 新列式测试 FAIL，实际记录数为 0。

- [ ] **Step 4: 实现统一行还原**

对象数组存在时直接返回；列式键存在时验证三个列表、行数和列数，然后产生：

```python
{"record_id": record_id, "fields": dict(zip(fields, values))}
```

`list_records()` 使用还原后的本页行数推进 offset。列式字段缺失或长度不一致抛出 `LarkCliError`。

- [ ] **Step 5: 运行飞书解析测试**

Run: `$env:PYTHONPATH='src'; python -m pytest tests/test_feishu.py -q`

Expected: 列式、分页、结构错误和对象数组兼容测试全部 PASS。

- [ ] **Step 6: 提交响应解析**

```powershell
git add src/arrival_notification/lark_cli.py tests/test_feishu.py
git commit -m "fix: parse lark columnar records"
```

---

### Task 2: 规划稳定去重与删除合并

**Files:**
- Modify: `src/arrival_notification/reconcile.py`
- Modify: `tests/test_feishu.py`

**Interfaces:**
- Produces: `DedupResult(existing: dict[str, BaseRecord], duplicates: list[BaseRecord], duplicate_order_codes: int)`
- Produces: `deduplicate_records(records: list[BaseRecord]) -> DedupResult`
- Modify: `plan_base_changes(ready_orders, existing, duplicate_records=()) -> ChangeSet`

- [ ] **Step 1: 写保留优先级失败测试**

对同一订单构造待处理无备注、待处理有备注、已处理三条记录，断言保留已处理；移除已处理后断言保留有备注；状态和备注相同时断言保留输入第一条。断言多余副本顺序稳定，`duplicate_order_codes == 1`。

- [ ] **Step 2: 写空订单与删除合并失败测试**

断言两个空订单号记录不进入 existing 或 duplicates；将重复副本传给 `plan_base_changes()`，断言它与“不再满足库存”的业务删除合并，且相同 record_id 只出现一次。

- [ ] **Step 3: 运行测试确认函数缺失失败**

Run: `$env:PYTHONPATH='src'; python -m pytest tests/test_feishu.py -q`

Expected: FAIL，无法导入 `deduplicate_records`。

- [ ] **Step 4: 实现稳定去重**

按输入顺序分组，使用 `(row.status == "已处理", bool(row.user_note.strip()))` 评分；只在分数严格更高时替换保留项，保证同分时第一条胜出。收集其他记录为 duplicates。

- [ ] **Step 5: 实现删除集合合并**

`plan_base_changes()` 将原业务删除和 duplicate_records 合并，以非空 `record_id` 为键去重；对没有 record_id 的测试/新增对象按对象身份只保留一次。新增和更新规则保持不变。

- [ ] **Step 6: 运行去重与原协调测试**

Run: `$env:PYTHONPATH='src'; python -m pytest tests/test_feishu.py -q`

Expected: PASS。

- [ ] **Step 7: 提交去重规划**

```powershell
git add src/arrival_notification/reconcile.py tests/test_feishu.py
git commit -m "fix: deduplicate lark orders before reconcile"
```

---

### Task 3: 接入每次运行去重并验证统计

**Files:**
- Modify: `src/arrival_notification/cli.py`
- Modify: `tests/test_cli.py`

**Interfaces:**
- Consumes: `deduplicate_records(records)` 和 `plan_base_changes(..., duplicate_records)`
- Produces: 正确的 existing 映射、删除计划和脱敏聚合日志

- [ ] **Step 1: 扩展运行编排失败测试**

让 FakeLark 首次返回 10 条记录，其中 8 条待处理唯一订单和 2 条重复副本。断言 `notify_operators` 接收到清理后/重新读取的 8 条待处理记录；传给 `apply_changes` 的变化集中包含重复副本删除；日志包含 `飞书记录读取 total=10`、`重复订单 duplicate_orders=2 duplicate_records=2` 和最终变更数量。

- [ ] **Step 2: 写幂等规划测试**

对清理后的 8 条记录再次执行相同 ready 输入，断言 create 为 0、duplicates 为 0，不会再次新增或删除。

- [ ] **Step 3: 运行 CLI 测试确认未接入去重而失败**

Run: `$env:PYTHONPATH='src'; python -m pytest tests/test_cli.py -q`

Expected: FAIL，日志缺少重复统计且删除计划不含副本。

- [ ] **Step 4: 接入编排**

首次 `list_records()` 后记录总数，调用 `deduplicate_records()`；用结果 existing 执行已处理回写和业务协调；把 duplicates 传给 `plan_base_changes()`。记录重复订单组数和副本数，日志不包含具体标识。

- [ ] **Step 5: 运行完整验证**

```powershell
$env:PYTHONPATH='src'
python -m pytest -q
python -m compileall -q src
git diff --check
```

Expected: 所有测试通过、源码编译成功、无空白错误。

- [ ] **Step 6: 提交编排修复**

```powershell
git add src/arrival_notification/cli.py tests/test_cli.py
git commit -m "fix: reconcile duplicate lark orders on every run"
```
