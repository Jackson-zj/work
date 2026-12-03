# 可组合数量统计 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将未完成订单按明细最简整数配比计算可组合数量，只同步数量大于 0 的订单，并在飞书多维表格中维护“可组合数量”数字字段。

**Architecture:** 库存层将正数 SKU 需求合并并以最大公约数约简，再返回库存可支持的最小组合数。评估层把数量附加到不可变订单模型，对账层和飞书适配层统一读取、比较与写入该字段；Base 初始化阶段负责为旧表补建字段。

**Tech Stack:** Python 3.11、dataclasses、math.gcd、pytest、lark-cli、飞书 Base。

## Global Constraints

- 需求量为 0 或负数的明细不参与配比与数量判断。
- 重复 SKU 先合并正数需求量，再计算所有有效 SKU 需求量的最大公约数。
- 每个订单独立使用库存快照测算，不在订单之间扣减库存。
- 可组合数量向下取整，结果为 0 的订单不写入或保留为待处理表格记录。
- “可组合数量”为数字字段，位于“订单备注”之后；旧 Base 缺失该字段时自动补建。
- 保留现有处理状态、处理时间、人工备注、通知和订单完成逻辑。

---

### Task 1: 最简配比与可组合数量

**Files:**
- Modify: `src/arrival_notification/inventory.py`
- Test: `tests/test_core.py`

**Interfaces:**
- Consumes: `OrderDetail.lines: tuple[OrderLine, ...]`、`inventory: Mapping[str, int]`
- Produces: `composable_quantity(order: OrderDetail, inventory: Mapping[str, int]) -> int`

- [ ] **Step 1: 写出失败测试**

```python
from arrival_notification.inventory import aggregate_demand, composable_quantity

def test_composable_quantity_reduces_ratio_and_rounds_down():
    order = OrderDetail("A", "", "op", NOW, NOW, (
        OrderLine("A", 30), OrderLine("B", 50), OrderLine("C", 100),
    ))
    assert composable_quantity(order, {"A": 95, "B": 260, "C": 1050}) == 31

def test_composable_quantity_ignores_zero_and_combines_duplicate_skus():
    order = OrderDetail("A", "", "op", NOW, NOW, (
        OrderLine("A", 2), OrderLine("A", 4), OrderLine("B", 0), OrderLine("C", 9),
    ))
    assert composable_quantity(order, {"A": 10, "C": 10}) == 3

@pytest.mark.parametrize("inventory", [{}, {"A": 0}])
def test_composable_quantity_returns_zero_without_usable_inventory(inventory):
    order = OrderDetail("A", "", "op", NOW, NOW, (OrderLine("A", 2),))
    assert composable_quantity(order, inventory) == 0

def test_composable_quantity_returns_zero_without_positive_demand():
    order = OrderDetail("A", "", "op", NOW, NOW, (
        OrderLine("A", 0), OrderLine("B", -2),
    ))
    assert composable_quantity(order, {"A": 5, "B": 5}) == 0
```

- [ ] **Step 2: 运行测试并确认因函数缺失而失败**

Run: `pytest tests/test_core.py -q`
Expected: FAIL，导入 `composable_quantity` 失败。

- [ ] **Step 3: 实现最小算法**

```python
from functools import reduce
from math import gcd

def composable_quantity(order: OrderDetail, inventory: Mapping[str, int]) -> int:
    demand = aggregate_demand(order.lines)
    if not demand:
        return 0
    divisor = reduce(gcd, demand.values())
    return min(max(0, int(inventory.get(sku, 0))) // (quantity // divisor)
               for sku, quantity in demand.items())
```

删除不再使用的 `is_ready`，保留 `aggregate_demand` 对非正数明细的过滤。

- [ ] **Step 4: 运行核心测试**

Run: `pytest tests/test_core.py -q`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add tests/test_core.py src/arrival_notification/inventory.py
git commit -m "feat: calculate composable inventory quantity"
```

### Task 2: 评估层传递可组合数量

**Files:**
- Modify: `src/arrival_notification/models.py`
- Modify: `src/arrival_notification/app.py`
- Test: `tests/test_app.py`

**Interfaces:**
- Consumes: Task 1 的 `composable_quantity(order, inventory) -> int`
- Produces: `OrderDetail.composable_quantity: int = 0`；`evaluate_pending_orders(...) -> dict[str, OrderDetail]`

- [ ] **Step 1: 写出失败测试**

```python
def test_evaluate_pending_orders_returns_positive_composable_quantities():
    class Saihe:
        def get_order(self, code):
            lines = (OrderLine("A", 30), OrderLine("B", 50)) if code == "READY" else (OrderLine("C", 4),)
            return OrderDetail(code, "", "op", NOW, NOW, lines)
        def get_inventory(self, skus):
            return {"A": 95, "B": 260, "C": 0}

    ready = evaluate_pending_orders(["READY", "EMPTY"], Saihe())

    assert list(ready) == ["READY"]
    assert ready["READY"].composable_quantity == 31
```

- [ ] **Step 2: 运行测试并确认数量字段缺失**

Run: `pytest tests/test_app.py -q`
Expected: FAIL，`OrderDetail` 没有 `composable_quantity` 或旧布尔判断产生错误结果。

- [ ] **Step 3: 扩展订单模型并更新评估逻辑**

```python
@dataclass(frozen=True)
class OrderDetail:
    # 现有字段保持原顺序
    composable_quantity: int = 0

def evaluate_pending_orders(order_codes, saihe):
    orders = {code: saihe.get_order(code) for code in order_codes}
    skus = sorted({sku for order in orders.values() for sku in aggregate_demand(order.lines)})
    inventory = saihe.get_inventory(skus)
    evaluated = {
        code: replace(order, composable_quantity=composable_quantity(order, inventory))
        for code, order in orders.items()
    }
    return {code: order for code, order in evaluated.items() if order.composable_quantity > 0}
```

从 `dataclasses` 导入 `replace`，并从库存模块导入 `composable_quantity`。

- [ ] **Step 4: 运行评估与核心测试**

Run: `pytest tests/test_app.py tests/test_core.py -q`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add tests/test_app.py src/arrival_notification/models.py src/arrival_notification/app.py
git commit -m "feat: attach composable quantity to ready orders"
```

### Task 3: 对账模型比较可组合数量

**Files:**
- Modify: `src/arrival_notification/models.py`
- Modify: `src/arrival_notification/reconcile.py`
- Test: `tests/test_feishu.py`

**Interfaces:**
- Consumes: `OrderDetail.composable_quantity: int`
- Produces: `BaseRecord.composable_quantity: int = 0`，并将其作为系统管理字段参与 `plan_base_changes`

- [ ] **Step 1: 写出失败测试**

```python
def test_diff_updates_changed_composable_quantity_and_preserves_user_fields():
    current = BaseRecord("rec_KEEP", "KEEP", "desc", "A", NOW, NOW,
                         "已处理", NOW, "keep me", 2)
    target = OrderDetail("KEEP", "desc", "A", NOW, NOW, (OrderLine("S", 1),), 5)

    changes = plan_base_changes({"KEEP": target}, {"KEEP": current})

    assert changes.update[0].composable_quantity == 5
    assert changes.update[0].status == "已处理"
    assert changes.update[0].user_note == "keep me"
    assert changes.update_fields == {"KEEP": ("可组合数量",)}
```

- [ ] **Step 2: 运行测试并确认模型或差异字段缺失**

Run: `pytest tests/test_feishu.py::test_diff_updates_changed_composable_quantity_and_preserves_user_fields -q`
Expected: FAIL。

- [ ] **Step 3: 实现模型转换和差异比较**

在 `BaseRecord` 末尾增加 `composable_quantity: int = 0`，避免破坏现有位置参数；在 `_SAIHE_FIELDS` 增加 `("composable_quantity", "可组合数量")`；在 `_convert` 创建 `BaseRecord` 时把 `order.composable_quantity` 传入末尾字段。

- [ ] **Step 4: 运行飞书对账测试**

Run: `pytest tests/test_feishu.py -q`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add tests/test_feishu.py src/arrival_notification/models.py src/arrival_notification/reconcile.py
git commit -m "feat: reconcile composable quantity changes"
```

### Task 4: Base 字段创建、兼容与记录读写

**Files:**
- Modify: `src/arrival_notification/lark_cli.py`
- Modify: `src/arrival_notification/cli.py`
- Test: `tests/test_feishu.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `BaseRecord.composable_quantity: int`
- Produces: `LarkCli.ensure_composable_quantity_field(resource: FeishuResource) -> None`，并在读写记录时映射“可组合数量”

- [ ] **Step 1: 写出新建 Base 字段顺序与类型的失败测试**

```python
def test_create_base_places_numeric_composable_quantity_after_description():
    calls = []
    cli = LarkCli("lark-cli.cmd", runner=lambda args, **kwargs: (calls.append(args) or Result(0, '{"ok":true,"data":{}}')))
    cli.create_base("base", "table")
    fields = json.loads(calls[0][calls[0].index("--fields") + 1])
    names = [field["name"] for field in fields]
    index = names.index("订单备注")
    assert fields[index + 1] == {"name": "可组合数量", "type": "number"}
```

- [ ] **Step 2: 写出旧 Base 补字段的失败测试**

```python
def test_ensure_composable_quantity_field_creates_only_when_missing():
    class FakeLark(LarkCli):
        def __init__(self, existing): self.existing, self.calls = existing, []
        def run(self, args, **kwargs):
            self.calls.append(args)
            if "+field-list" in args:
                return {"items": [{"field_name": name} for name in self.existing]}
            return {}

    missing = FakeLark(["系统订单号", "订单备注"])
    missing.ensure_composable_quantity_field(FeishuResource("app", "table", "url"))
    assert any("+field-create" in call and "可组合数量" in call for call in missing.calls)

    present = FakeLark(["系统订单号", "订单备注", "可组合数量"])
    present.ensure_composable_quantity_field(FeishuResource("app", "table", "url"))
    assert not any("+field-create" in call for call in present.calls)
```

- [ ] **Step 3: 写出记录读写的失败测试**

```python
def test_record_round_trip_includes_composable_quantity():
    row = BaseRecord("rec", "ORDER", "desc", "A", NOW, NOW, composable_quantity=31)
    payload = LarkCli._fields(row, {"A": "ou_a"})
    assert payload["可组合数量"] == 31
```

扩展现有 `list_records` 测试，使返回字段包含 `"可组合数量": 31`，并断言 `rows[0].composable_quantity == 31`。

- [ ] **Step 4: 运行测试并确认缺少字段行为**

Run: `pytest tests/test_feishu.py tests/test_cli.py -q`
Expected: FAIL，字段定义、补建方法和记录映射尚不存在。

- [ ] **Step 5: 实现 Base 字段与记录映射**

在 `create_base` 的字段数组中紧跟“订单备注”加入 `{"name":"可组合数量","type":"number"}`。实现 `ensure_composable_quantity_field`：调用 `base +field-list --base-token ... --table-id ...`，检查结构化 `items`/`fields` 中的 `field_name` 或 `name`；缺失时调用 `base +field-create` 并传入名称与数字类型。`list_records` 用 `int(f.get("可组合数量") or 0)` 规范化读取；`_fields` 写入整数。

在 `execute` 的 `prepare_lark_base` 阶段、`ensure_base` 返回后调用 `lark.ensure_composable_quantity_field(resource)`。测试替身增加空实现或相应断言，保证初始化模式和正常模式都会检查字段。

- [ ] **Step 6: 运行飞书和 CLI 测试**

Run: `pytest tests/test_feishu.py tests/test_cli.py -q`
Expected: PASS。

- [ ] **Step 7: 提交**

```bash
git add tests/test_feishu.py tests/test_cli.py src/arrival_notification/lark_cli.py src/arrival_notification/cli.py
git commit -m "feat: sync composable quantity to lark base"
```

### Task 5: 文档、日志与全量回归

**Files:**
- Modify: `README.md`
- Modify: `src/arrival_notification/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: 前四个任务的完整同步行为
- Produces: 用户可见说明和准确运行日志

- [ ] **Step 1: 更新日志测试**

将 `tests/test_cli.py` 中旧断言 `库存条件满足 ready=...` 改为 `可组合订单 ready=...`，并让测试订单携带非零 `composable_quantity`。

- [ ] **Step 2: 运行 CLI 测试并确认旧日志断言失败**

Run: `pytest tests/test_cli.py -q`
Expected: FAIL，实际日志仍为旧文案。

- [ ] **Step 3: 更新日志与 README**

将运行日志改为 `可组合订单 ready=%d`。README 将“全部 SKU 均满足需求”改为：订单正数需求先合并并约简为最简配比，按库存计算可组合数量；零需求不参与；数量为 0 不入表；订单之间独立测算。

- [ ] **Step 4: 运行全量验证**

Run: `pytest -q`
Expected: 所有测试 PASS，无错误或警告。

Run: `git diff --check`
Expected: 无输出，退出码 0。

- [ ] **Step 5: 提交**

```bash
git add README.md tests/test_cli.py src/arrival_notification/cli.py
git commit -m "docs: describe composable quantity synchronization"
```
