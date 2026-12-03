# 到货提醒统计与卡片样式 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 正确统计飞书多维表格中的待处理记录，并将群汇总卡和运营私聊卡调整为已确认的视觉样式。

**Architecture:** 在 `LarkCli.list_records()` 的外部数据边界规范化飞书单选值，业务层继续只比较纯字符串状态。卡片构建函数只负责把 `NotificationStats` 和待处理数量转换为飞书 schema 2.0 卡片，不改变通知发送策略。

**Tech Stack:** Python 3.11、pytest、飞书卡片 JSON schema 2.0、lark-cli

## Global Constraints

- “到货提醒总数”只统计“处理状态 = 待处理”的记录。
- 群汇总卡使用蓝色日报式指标宫格。
- 运营私聊卡使用黄色告警语义、橙色数量、黄色提示区和蓝色“立即处理”按钮。
- 不改变通知模式、接收人映射、发送次数或多维表格字段结构。

---

### Task 1: 规范化飞书单选状态

**Files:**
- Modify: `src/arrival_notification/lark_cli.py`
- Test: `tests/test_feishu.py`

**Interfaces:**
- Consumes: 飞书字段原始值 `str | dict | list | None`
- Produces: `LarkCli._select_name(value) -> str`，并由 `list_records()` 写入 `BaseRecord.status`

- [ ] **Step 1: 写失败测试**

新增参数化测试，构造 `record-list` 返回值中的“处理状态”为以下三种输入，并断言结果都是 `待处理`：

```python
@pytest.mark.parametrize("raw_status", [
    "待处理",
    {"name": "待处理"},
    [{"name": "待处理"}],
])
def test_list_records_normalizes_select_status(raw_status):
    # FakeLark.run 返回一条包含 raw_status 的完整记录
    rows = FakeLark(raw_status).list_records(FeishuResource("app", "table", "https://base"))
    assert rows[0].status == "待处理"
```

- [ ] **Step 2: 验证测试因对象和列表被字符串化而失败**

Run: `$env:PYTHONPATH='src'; python -m pytest tests/test_feishu.py::test_list_records_normalizes_select_status -q`

Expected: 对象和列表用例 FAIL，实际值为字典或列表的字符串形式。

- [ ] **Step 3: 实现最小规范化函数**

在 `LarkCli` 中增加：

```python
@staticmethod
def _select_name(value) -> str:
    if isinstance(value, list):
        value = value[0] if value else ""
    if isinstance(value, dict):
        value = value.get("name") or value.get("text") or ""
    return str(value or "")
```

`list_records()` 创建 `BaseRecord` 时对“处理状态”调用该函数，并在空值时回退为 `待处理`。

- [ ] **Step 4: 运行状态解析与通知统计测试**

Run: `$env:PYTHONPATH='src'; python -m pytest tests/test_feishu.py -q`

Expected: PASS，现有通知统计行为不变。

- [ ] **Step 5: 提交状态解析修复**

```powershell
git add src/arrival_notification/lark_cli.py tests/test_feishu.py
git commit -m "fix: normalize lark select status values"
```

---

### Task 2: 重做群运行汇总卡

**Files:**
- Modify: `src/arrival_notification/notifications.py`
- Test: `tests/test_feishu.py`

**Interfaces:**
- Consumes: `build_group_card(stats: NotificationStats, base_url: str, status="success")`
- Produces: 飞书 webhook `interactive` 消息，包含两行指标宫格、模式说明和明细按钮

- [ ] **Step 1: 写失败测试**

构造 `NotificationStats(8, 3, 2, 2, 0, "test")`，断言：标题为“到货提醒运行汇总”；第一行标签为“到货提醒总数/应通知运营/实际尝试”；第二行标签为“私聊成功/私聊失败”；成功数字使用绿色、失败数字使用红色；存在“测试通知”说明和“查看到货提醒明细”按钮，按钮 URL 为 `https://base`。

- [ ] **Step 2: 验证旧 Markdown 汇总测试失败**

Run: `$env:PYTHONPATH='src'; python -m pytest tests/test_feishu.py::test_group_card_uses_inventory_warning_grid_style -q`

Expected: FAIL，因为旧卡片只有单个 Markdown 元素。

- [ ] **Step 3: 实现指标块与群卡布局**

在 `notifications.py` 增加内部构建器：

```python
def _metric(value: int, label: str, color: str | None = None) -> dict:
    number = str(value) if color is None else f"<font color='{color}'>{value}</font>"
    return {"tag": "column", "width": "weighted", "weight": 1,
            "background_style": "grey-50", "padding": "12px",
            "elements": [{"tag": "markdown", "content": f"## {number}", "text_align": "center"},
                         {"tag": "markdown", "content": f"<font color='grey'>{label}</font>", "text_align": "center"}]}
```

`build_group_card()` 使用蓝色标题模板；第一行 3 列、第二行 2 列；成功使用 `green`，失败使用 `red`；末尾添加 `type="primary"`、`width="fill"` 的“查看到货提醒明细”按钮。

- [ ] **Step 4: 运行群卡测试**

Run: `$env:PYTHONPATH='src'; python -m pytest tests/test_feishu.py::test_group_card_uses_inventory_warning_grid_style -q`

Expected: PASS。

- [ ] **Step 5: 提交群卡改动**

```powershell
git add src/arrival_notification/notifications.py tests/test_feishu.py
git commit -m "feat: refresh arrival summary card"
```

---

### Task 3: 统一运营黄色告警卡并完成验证

**Files:**
- Modify: `src/arrival_notification/notifications.py`
- Test: `tests/test_feishu.py`

**Interfaces:**
- Consumes: `build_operator_card(count: int, base_url: str)`
- Produces: 黄色运营私聊卡，发送逻辑仍由 `notify_operators()` 调用

- [ ] **Step 1: 写失败测试**

断言 `build_operator_card(3, "https://base")` 包含标题“待处理到货提醒”、橙色数字 3、标签“条到货提醒待处理”、提示“请核对到货订单，并在多维表格中更新处理状态与备注。”，以及 URL 为 `https://base` 的蓝色通栏“立即处理”按钮。

- [ ] **Step 2: 验证当前运营卡样式测试失败**

Run: `$env:PYTHONPATH='src'; python -m pytest tests/test_feishu.py::test_operator_card_uses_yellow_alert_style -q`

Expected: FAIL，因为当前卡片缺少确认后的标题、提示区和按钮文案。

- [ ] **Step 3: 实现黄色私聊卡**

保持 schema 2.0；标题模板设为 `yellow` 并使用告警图标；数量区使用橙色大号数字；提示区使用 `yellow-50` 背景；按钮设置 `type="primary_filled"`、`width="fill"`、文案“立即处理”，行为为打开 `base_url`。

- [ ] **Step 4: 运行完整验证**

```powershell
$env:PYTHONPATH='src'
python -m pytest -q
python -m compileall -q src
git diff --check
```

Expected: 全部测试通过、源码编译成功、无空白错误。

- [ ] **Step 5: 提交运营卡改动**

```powershell
git add src/arrival_notification/notifications.py tests/test_feishu.py
git commit -m "feat: style operator arrival alerts"
```
