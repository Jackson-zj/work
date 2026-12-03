# 可组合数量展示 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将飞书 Base 的“可组合数量”展示为 `可组合数/需求套数`。

**Architecture:** 库存层计算两个独立整数，业务模型和对账层保留它们，Base 边界负责文本格式化、兼容解析及字段类型迁移。现有订单筛选仍只依据可组合数。

**Tech Stack:** Python 3.11、pytest、lark-cli Base shortcuts。

## Global Constraints

- 需求套数为有效 SKU 汇总需求量的最大公约数。
- 可组合数保持现有最简配比算法。
- 字段名保持“可组合数量”，已有数字字段原地安全转换为文本。
- 不改变通知、处理状态、人工备注及订单完成逻辑。

---

### Task 1: 计算需求套数

**Files:**
- Modify: `src/arrival_notification/inventory.py`
- Test: `tests/test_core.py`

**Interfaces:**
- Produces: `composition_quantities(order, inventory) -> tuple[int, int]`，依次返回可组合数和需求套数。

- [ ] 写入失败测试：A=300、B=500 且库存支持 50 套时返回 `(50, 100)`；无有效需求返回 `(0, 0)`。
- [ ] 运行定向测试，确认因接口缺失而失败。
- [ ] 实现最小计算逻辑，并让现有 `composable_quantity()` 委托新接口以保持兼容。
- [ ] 运行定向测试确认通过。

### Task 2: 模型与对账传播需求套数

**Files:**
- Modify: `src/arrival_notification/models.py`
- Modify: `src/arrival_notification/inventory.py`
- Modify: `src/arrival_notification/reconcile.py`
- Modify: `src/arrival_notification/app.py`
- Test: `tests/test_core.py`
- Test: `tests/test_feishu.py`

**Interfaces:**
- Consumes: `composition_quantities(order, inventory)`。
- Produces: `OrderDetail.required_quantity` 与 `BaseRecord.required_quantity` 整数字段。

- [ ] 写入失败测试：评估结果携带需求套数；仅需求套数变化也会产生“可组合数量”更新。
- [ ] 运行定向测试并确认预期失败。
- [ ] 添加字段并在评估、转换与差异比较中传播。
- [ ] 运行相关测试确认通过。

### Task 3: Base 文本字段迁移与读写

**Files:**
- Modify: `src/arrival_notification/lark_cli.py`
- Modify: `src/arrival_notification/cli.py`
- Test: `tests/test_feishu.py`

**Interfaces:**
- Produces: `LarkCli.ensure_composable_quantity_field()` 保证字段为文本；Base 单元格写入 `50/100` 并解析回两个整数。

- [ ] 写入失败测试：新建字段为文本、数字字段执行 `+field-update --yes`、文本字段无操作、写入 `50/100`、读取纯文本/结构化文本/旧数字。
- [ ] 运行定向测试确认因旧数字字段行为而失败。
- [ ] 实现字段检查迁移、格式化和兼容解析，并保持同步前调用顺序。
- [ ] 运行 Base 相关测试确认通过。
- [ ] 运行完整 `pytest`，检查设计要求与差异后提交实现。
