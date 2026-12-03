# 按配置运营人员过滤订单 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 只评估配置人员的订单，并让未配置人员的待处理 Base 旧记录按现有对账规则删除。

**Architecture:** 订单详情读取后，在库存查询前按允许人员集合过滤；CLI 从 `operator_open_ids` 传入人员名。Base 对账和写入防御校验保持不变。

**Tech Stack:** Python 3.11、pytest。

## Global Constraints

- 未配置人员不是错误，不进入库存查询与可组合结果。
- 所有订单均被过滤时不调用库存接口。
- 待处理旧记录照常删除，已处理旧记录不直接删除。
- 不在日志中输出被过滤人员姓名或 open_id。

---

### Task 1: 评估层过滤配置人员

**Files:**
- Modify: `src/arrival_notification/app.py`
- Test: `tests/test_app.py`

**Interfaces:**
- Produces: `evaluate_pending_orders(order_codes, saihe, allowed_operators) -> dict[str, OrderDetail]`

- [ ] **Step 1: 写失败测试**

```python
def test_evaluate_pending_orders_filters_operators_before_inventory_lookup():
    class Saihe:
        def __init__(self): self.inventory_skus = None
        def get_order(self, code):
            operator = "运营" if code == "KEEP" else "乔艳丽"
            return OrderDetail(code, "", operator, NOW, NOW, (OrderLine(code, 1),))
        def get_inventory(self, skus):
            self.inventory_skus = skus
            return {"KEEP": 2, "SKIP": 2}
    saihe = Saihe()
    ready = evaluate_pending_orders(["KEEP", "SKIP"], saihe, {"运营"})
    assert list(ready) == ["KEEP"]
    assert saihe.inventory_skus == ["KEEP"]

def test_evaluate_pending_orders_skips_inventory_when_no_operator_is_allowed():
    class Saihe:
        def get_order(self, code):
            return OrderDetail(code, "", "乔艳丽", NOW, NOW, (OrderLine("SKU", 1),))
        def get_inventory(self, skus):
            raise AssertionError("inventory must not be called")
    assert evaluate_pending_orders(["SKIP"], Saihe(), {"运营"}) == {}
```

- [ ] **Step 2: 验证失败**

Run: `pytest tests/test_app.py -q`
Expected: FAIL，函数尚不接受允许人员集合。

- [ ] **Step 3: 最小实现**

```python
def evaluate_pending_orders(order_codes, saihe, allowed_operators):
    orders = {code: saihe.get_order(code) for code in order_codes}
    orders = {code: order for code, order in orders.items()
              if order.operator in allowed_operators}
    skus = sorted({sku for order in orders.values() for sku in aggregate_demand(order.lines)})
    if not skus:
        return {}
    # 其余计算保持不变
```

- [ ] **Step 4: 验证通过**

Run: `pytest tests/test_app.py -q`
Expected: PASS。

### Task 2: CLI 传入配置人员范围

**Files:**
- Modify: `src/arrival_notification/cli.py:98`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: Task 1 的 `allowed_operators`

- [ ] **Step 1: 写失败测试**

在现有运行阶段测试中捕获 `evaluate_pending_orders` 第三个参数：

```python
def fake_evaluate(codes, saihe, allowed_operators):
    captured["allowed_operators"] = allowed_operators
    return {f"READY-{index}": object() for index in range(8)}

assert captured["allowed_operators"] == {"A"}
```

- [ ] **Step 2: 验证失败**

Run: `pytest tests/test_cli.py -q`
Expected: FAIL，CLI 仍只传两个参数。

- [ ] **Step 3: 最小实现**

```python
ready = evaluate_pending_orders(pending_codes, saihe, set(cfg.operator_open_ids))
```

- [ ] **Step 4: 全量验证与提交**

Run: `pytest -q`
Expected: 全量 PASS。

Run: `git diff --check`
Expected: 无输出。

```bash
git add src/arrival_notification/app.py src/arrival_notification/cli.py tests/test_app.py tests/test_cli.py
git commit -m "feat: skip orders from unconfigured operators"
```
