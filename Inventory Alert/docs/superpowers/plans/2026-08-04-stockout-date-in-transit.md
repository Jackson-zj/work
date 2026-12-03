# 在途数量与预计断货日期实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将运输途中与采购中合并为在途数量，并基于两段日销预测生成预计断货日期和可自动清除的系统提示。

**Architecture:** 在独立纯函数中按当月剩余区间和下月区间计算日销、断货日期与系统提示，`evaluate_inventory` 负责把结果装配进领域模型。Base schema 复用原运输途中字段并改名，记录同步集中管理日期和系统提示；用户备注保持不受管。

**Tech Stack:** Python 3.11+、`datetime`、`calendar`、`Decimal`、pytest、Feishu Base OpenAPI。

## Global Constraints

- 在途数量固定为 `运输途中 + 采购中`。
- 可支撑库存和预计缺口现有公式保持不变。
- 2 日起当月平均日销为 `当月销量 ÷ (处理日号 - 1)`；1 日使用当月计划平均日销。
- 下月平均日销为 `下月计划 ÷ 下月总天数`。
- 处理日计作第一个消耗日；4 日库存 10、日销 3 的预计断货日期为 7 日。
- 预测最多到下个月最后一天；覆盖该范围后预计断货日期留空。
- 系统提示使用独立字段，固定文本为“目前日均销量低于当月目标，可能不会断货”。
- 用户“备注”、处理状态和处理时间不得被业务同步覆盖。
- 已有“采购中”字段隐藏保留，不调用删除字段 API。

---

### Task 1: 纯断货日期预测

**Files:**
- Create: `app/stockout_forecast.py`
- Create: `tests/test_stockout_forecast.py`

**Interfaces:**
- Produces: `StockoutForecast(estimated_stockout_date: date | None, system_notice: str)`
- Produces: `forecast_stockout(run_date: date, support_stock: Decimal, current_month_sales: Decimal, current_target: Decimal, next_target: Decimal) -> StockoutForecast`

- [ ] **Step 1: 写失败测试**

用显式日期和 `Decimal` 建立表驱动测试，至少包含：4 日销量除以 3、1 日使用计划日销、
当月跨下月、恰好月末售罄、库存为零、零日销、覆盖下月底。核心断言示例：

```python
def test_processing_day_is_first_consumption_day():
    result = forecast_stockout(
        date(2026, 8, 4), Decimal("10"), Decimal("9"),
        Decimal("93"), Decimal("0"),
    )
    assert result.estimated_stockout_date == date(2026, 8, 7)
```

增加系统提示测试：完整销售日存在、实际平均日销低于计划平均且覆盖下月底时写固定文本；
日销恢复、日期进入预测范围或每月 1 日时为空。

- [ ] **Step 2: 验证测试按预期失败**

Run: `python -m pytest tests/test_stockout_forecast.py -q`
Expected: FAIL，原因是 `app.stockout_forecast` 尚不存在。

- [ ] **Step 3: 最小实现**

使用 `calendar.monthrange` 获取月天数，以 `ROUND_CEILING` 计算耗尽所需天数。按当月、下月
两个区间依次调用内部函数：若库存为零直接返回处理日；日销非正则跳过区间；库存小于
等于区间预测需求时返回 `start + ceil(stock/rate) - 1`，否则扣减需求进入下一段。

提示条件只使用实际平均日销与当月计划平均日销比较，不把 1 日的计划替代日销解释为
“目前日均销量”。

- [ ] **Step 4: 验证测试通过**

Run: `python -m pytest tests/test_stockout_forecast.py -q`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add app/stockout_forecast.py tests/test_stockout_forecast.py
git commit -m "feat: calculate estimated stockout dates"
```

### Task 2: 领域评估接入在途和预测结果

**Files:**
- Modify: `app/models.py`
- Modify: `app/alert_engine.py`
- Modify: `app/main.py`
- Modify: `app/multi_department.py`
- Test: `tests/test_alert_engine.py`
- Test: `tests/test_main.py`
- Test: `tests/test_multi_department.py`

**Interfaces:**
- Consumes: `forecast_stockout(...) -> StockoutForecast`
- Produces: `InventoryEvaluation.in_transit_stock: Decimal`
- Produces: `InventoryEvaluation.estimated_stockout_date: date | None`
- Produces: `InventoryEvaluation.system_notice: str`
- Changes: `evaluate_inventory(..., run_date: date | None = None)`；调用方生产路径必须显式传入本地处理日期。

- [ ] **Step 1: 写失败测试**

在 `tests/test_alert_engine.py` 增加固定 `run_date` 的断言：

```python
result, _ = evaluate_inventory(
    [plan({"2026-08": 93, "2026-09": 0})],
    [stock(5, 3, 2)], "2026-08",
    {KEY.asin: Decimal("9")}, run_date=date(2026, 8, 4),
)
assert result[0].in_transit_stock == Decimal("5")
assert result[0].estimated_stockout_date == date(2026, 8, 7)
```

现有可支撑库存和缺口断言继续锁定原公式。主流程测试记录传给 `evaluate_inventory` 的本地
日期，确保不是 UTC 日期，也不是隐式读取系统时钟。

- [ ] **Step 2: 验证测试按预期失败**

Run: `python -m pytest tests/test_alert_engine.py tests/test_main.py tests/test_multi_department.py -q`
Expected: FAIL，新增字段和 `run_date` 参数不存在。

- [ ] **Step 3: 最小实现**

扩展 `InventoryEvaluation`，在评估中计算 `in_transit_stock`，调用纯预测函数并写入日期与
提示。`main` 与 `multi_department` 把 `now.astimezone(ZoneInfo(settings.timezone)).date()`
传入每次正式评估；预评估如不需要日期，仍传同一处理日期以保持单一路径。

- [ ] **Step 4: 验证测试通过**

Run: `python -m pytest tests/test_stockout_forecast.py tests/test_alert_engine.py tests/test_main.py tests/test_multi_department.py -q`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add app/models.py app/alert_engine.py app/main.py app/multi_department.py tests/test_alert_engine.py tests/test_main.py tests/test_multi_department.py
git commit -m "feat: attach stockout forecast to inventory evaluations"
```

### Task 3: Base 字段迁移与可见顺序

**Files:**
- Modify: `app/feishu_base.py`
- Test: `tests/test_feishu_base.py`

**Interfaces:**
- Changes: `FIELD_SPECS` 删除受管 `purchasing`，将键 `delivering` 改为/迁移为 `in_transit`。
- Produces: `estimated_stockout_date` 日期时间字段与 `system_notice` 文本字段 ID。
- Migration: 发现旧“运输途中”时复用字段 ID并重命名为“在途数量”；旧“采购中”忽略。

- [ ] **Step 1: 写失败测试**

更新字段顺序测试为 19 个受管字段；模拟已有表同时包含“运输途中”“采购中”，断言：

```python
assert field_update_for("fld-delivering")["name"] == "在途数量"
assert not any(call_deletes_field("fld-purchasing") for call in calls)
assert visible_names[10:16] == [
    "在途数量", "海外库存", "可支撑库存", "预计缺口",
    "预计断货日期", "系统提示",
]
```

断言新建字段规格中日期字段格式为 `yyyy-MM-dd`，系统提示为文本；新表不创建“采购中”。

- [ ] **Step 2: 验证测试按预期失败**

Run: `python -m pytest tests/test_feishu_base.py -q`
Expected: FAIL，字段定义仍包含两项在途来源且缺少新字段。

- [ ] **Step 3: 最小实现**

调整 `FIELD_SPECS` 和字段匹配迁移逻辑。为 `in_transit` 增加旧名候选“运输途中”，校验到
旧字段时发送字段更新而非创建；不把“采购中”加入缺失、类型或可见字段校验。新增日期
字段使用现有 `datetime` 类型与 `yyyy-MM-dd` 格式。

- [ ] **Step 4: 验证测试通过**

Run: `python -m pytest tests/test_feishu_base.py -q`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add app/feishu_base.py tests/test_feishu_base.py
git commit -m "feat: migrate base to in-transit and stockout fields"
```

### Task 4: 记录同步日期、提示和用户字段保护

**Files:**
- Modify: `app/inventory_sync.py`
- Test: `tests/test_inventory_sync.py`
- Test: `tests/test_main.py`

**Interfaces:**
- Consumes: `InventoryEvaluation.in_transit_stock`、`estimated_stockout_date`、`system_notice`。
- Produces: Base 业务字段“在途数量”“预计断货日期”“系统提示”。
- Preserves: “备注”“处理状态”“开始预警时间”“处理完成时间”。

- [ ] **Step 1: 写失败测试**

更新创建载荷断言并增加更新清空行为：

```python
assert create["在途数量"] == 13
assert create["预计断货日期"] == expected_beijing_midnight_ms
assert create["系统提示"] == ""
```

远端已有日期和系统提示、期望值为空时，断言更新载荷显式包含空值；远端用户备注保持不进
入更新。用现有 `to_jsonable` 边界验证日期值最终是 Feishu 接受的整数毫秒时间戳。

- [ ] **Step 2: 验证测试按预期失败**

Run: `python -m pytest tests/test_inventory_sync.py tests/test_main.py -q`
Expected: FAIL，载荷仍写两列旧库存且缺少日期和提示。

- [ ] **Step 3: 最小实现**

`build_inventory_fields` 删除“运输途中”“采购中”，写入“在途数量”。将日期转为北京时间
零点的 aware `datetime` 或直接转毫秒值，空日期使用 `None`；系统提示始终写字符串，包括
空字符串。保持人工字段排除集合不变。

- [ ] **Step 4: 验证测试通过**

Run: `python -m pytest tests/test_inventory_sync.py tests/test_main.py -q`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add app/inventory_sync.py tests/test_inventory_sync.py tests/test_main.py
git commit -m "feat: sync stockout dates and system notices"
```

### Task 5: 通知、兼容快照与运维文档

**Files:**
- Modify: `app/notifier.py`
- Modify: `app/feishu_sheet.py`
- Modify: `tests/test_notifier.py`
- Modify: `tests/test_feishu_sheet.py`
- Modify: `README.md`
- Modify: `docs/pilot-checklist.md`

**Interfaces:**
- Notification: 单条文本显示“在途数量”和“预计断货日期”，空日期显示“暂无”。
- Snapshot: 用“在途数量”替代两个旧列，并增加“预计断货日期”。

- [ ] **Step 1: 写失败测试**

将通知测试从两项旧库存断言改为：

```python
assert "在途数量：13,000" in text
assert "预计断货日期：2026-08-17" in text
assert "运输途中：" not in text
assert "采购中：" not in text
```

增加空日期显示“预计断货日期：暂无”。快照测试断言列顺序和日期字符串/空值。

- [ ] **Step 2: 验证测试按预期失败**

Run: `python -m pytest tests/test_notifier.py tests/test_feishu_sheet.py -q`
Expected: FAIL，输出仍使用两列旧库存且没有日期。

- [ ] **Step 3: 最小实现**

更新格式化文本和快照表头/行值。README 更新公式、19 个受管字段、预测规则、系统提示
自动清除语义；pilot checklist 改为抽查在途合计、日期落点和用户备注保护。

- [ ] **Step 4: 验证测试通过**

Run: `python -m pytest tests/test_notifier.py tests/test_feishu_sheet.py -q`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add app/notifier.py app/feishu_sheet.py tests/test_notifier.py tests/test_feishu_sheet.py README.md docs/pilot-checklist.md
git commit -m "docs: expose stockout forecast in inventory outputs"
```

### Task 6: 完整回归与范围检查

**Files:**
- Verify only; no production file changes expected.

**Interfaces:**
- Verifies all preceding interfaces together.

- [ ] **Step 1: 编译检查**

Run: `python -m compileall -q app tests`
Expected: exit 0。

- [ ] **Step 2: 聚焦回归**

Run: `python -m pytest tests/test_stockout_forecast.py tests/test_alert_engine.py tests/test_inventory_sync.py tests/test_feishu_base.py tests/test_notifier.py tests/test_feishu_sheet.py tests/test_main.py tests/test_multi_department.py -q`
Expected: PASS。

- [ ] **Step 3: 完整测试套件**

Run: `python -m pytest -q`
Expected: PASS，无失败和新增警告。

- [ ] **Step 4: 变更范围检查**

Run: `git diff --check; if ($LASTEXITCODE -eq 0) { git status --short }`
Expected: `git diff --check` 无输出；状态不包含 `.env`、Excel、SQLite、回执、日志、浏览器资料或测试临时目录。

- [ ] **Step 5: 提交剩余必要修正**

若验证只产生缓存则清理缓存且不提交；若为满足已定义测试产生必要修正，只暂存对应源码和
测试，提交信息使用：

```bash
git commit -m "fix: complete stockout forecast integration"
```
