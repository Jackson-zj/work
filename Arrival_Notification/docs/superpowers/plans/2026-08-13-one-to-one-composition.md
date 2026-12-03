# 默认 1:1 可组合数量 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将可组合数量改为参与 SKU 的最小库存，需求数改为最小正需求量。

**Architecture:** 保留 `composition_quantities()` 接口和下游数据流，只替换库存模块内部算法。订单是否进入 Base 继续由可组合数量大于 0 决定。

**Tech Stack:** Python 3.11、pytest。

## Global Constraints

- 重复 SKU 先汇总，非正需求不参与。
- 缺失或零库存使可组合数量为 0。
- Base 展示格式保持 `可组合数量/需求数`。

---

### Task 1: 替换组合算法

**Files:**
- Modify: `src/arrival_notification/inventory.py`
- Modify: `README.md`
- Test: `tests/test_core.py`
- Test: `tests/test_app.py`

**Interfaces:**
- Keeps: `composition_quantities(order, inventory) -> tuple[int, int]`。

- [ ] 修改测试，断言需求 A=30/B=50/C=0、库存 A=95/B=20 时返回 `(20, 30)`，并覆盖重复 SKU、缺失或零库存。
- [ ] 修改应用测试，断言 `0/50` 被过滤且正数结果按新规则传播。
- [ ] 运行定向测试，确认旧比例算法产生预期失败。
- [ ] 删除最大公约数和比例除法，分别取参与 SKU 的最小库存与最小需求。
- [ ] 更新 README，运行定向及全量测试并提交。
