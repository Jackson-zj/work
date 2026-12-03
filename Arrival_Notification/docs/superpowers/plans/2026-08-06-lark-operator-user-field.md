# 飞书运营人员字段写入 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将赛盒运营姓名通过 `config.yaml` 映射为飞书人员 `open_id` 写入“运营”字段，并在任一运营未映射时保证整批零写入。

**Architecture:** 业务模型继续保存运营姓名，飞书适配层负责人员 CellValue 的编解码及整批写前校验。配置加载层拒绝非法 open_id，应用入口将同一份姓名映射传给表格写入与通知发送。

**Tech Stack:** Python 3.11+、pytest、PyYAML、lark-cli、飞书 Base 人员 CellValue

## Global Constraints

- `config.yaml` 的 `operators` 是唯一“运营姓名 → open_id”映射来源。
- 任一新增或更新记录的运营未映射时，在任何飞书记录新增、更新或删除前失败。
- 本功能新增的日志和异常不得包含运营姓名、open_id、订单号或完整请求载荷。
- 业务模型、通知模式和赛盒订单模型保持不变。
- 保留工作区已有的 `config.example.yaml`、`src/arrival_notification/saihe.py`、`tests/test_saihe.py` 和 `data/` 修改，不覆盖、不提交。

---

### Task 1: 校验运营 open_id 配置

**Files:**
- Modify: `src/arrival_notification/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Consumes: `config.yaml` 中的 `operators: Mapping[str, object]`
- Produces: `AppConfig.operator_open_ids: dict[str, str]`，其中键非空且值以 `ou_` 开头

- [ ] **Step 1: 写失败测试**

在 `tests/test_config.py` 增加参数化测试，分别把映射值设为空字符串和 `user_123`，断言 `AppConfig.load()` 抛出不泄露具体值的 `ConfigError("operators must map names to valid open_ids")`：

```python
@pytest.mark.parametrize("operator_value", ["", "user_123"])
def test_rejects_invalid_operator_open_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operator_value: str
) -> None:
    write_config(tmp_path)
    text = (tmp_path / "config.yaml").read_text(encoding="utf-8")
    (tmp_path / "config.yaml").write_text(
        text.replace("ou_operator", operator_value), encoding="utf-8"
    )
    set_env(monkeypatch)

    with pytest.raises(ConfigError, match="operators must map names to valid open_ids"):
        AppConfig.load(tmp_path)
```

- [ ] **Step 2: 运行测试并确认按预期失败**

Run: `$env:PYTHONPATH='src'; .\.venv\Scripts\python.exe -m pytest tests/test_config.py::test_rejects_invalid_operator_open_ids -q`

Expected: FAIL，因为当前加载器接受空值和非 `ou_` 值。

- [ ] **Step 3: 写最小实现**

在 `AppConfig.load()` 构造返回值前规范化并校验映射：

```python
operators_raw = raw.get("operators") or {}
if not isinstance(operators_raw, dict):
    raise ConfigError("operators must be a mapping")
operator_open_ids = {
    str(name).strip(): str(open_id).strip()
    for name, open_id in operators_raw.items()
}
if any(not name or not open_id.startswith("ou_") for name, open_id in operator_open_ids.items()):
    raise ConfigError("operators must map names to valid open_ids")
```

将 `operator_open_ids` 传入 `AppConfig`，不再在构造表达式中重复转换。

- [ ] **Step 4: 运行配置测试**

Run: `$env:PYTHONPATH='src'; .\.venv\Scripts\python.exe -m pytest tests/test_config.py -q`

Expected: PASS。

- [ ] **Step 5: 提交本任务**

```powershell
git add -- src/arrival_notification/config.py tests/test_config.py
git commit -m "fix: validate operator open id mappings"
```

---

### Task 2: 人员字段编解码与写前原子校验

**Files:**
- Modify: `src/arrival_notification/lark_cli.py`
- Test: `tests/test_feishu.py`

**Interfaces:**
- Consumes: `LarkCli.apply_changes(resource: FeishuResource, changes: ChangeSet, operator_open_ids: dict[str, str]) -> None`
- Produces: “运营”人员 CellValue `[{"id": "ou_xxx"}]`
- Produces: `_user_name(value: object) -> str`，将人员对象或数组还原为显示名称

- [ ] **Step 1: 写人员读取失败测试**

扩展现有 `test_list_records_normalizes_select_status` 的假响应，使“运营”分别为单对象和单元素数组，并增加独立参数化测试：

```python
@pytest.mark.parametrize("raw_operator", [
    {"id": "ou_a", "name": "A"},
    [{"id": "ou_a", "name": "A"}],
])
def test_list_records_restores_user_field_name(raw_operator):
    class FakeLark(LarkCli):
        def __init__(self): pass
        def run(self, args, **kwargs):
            return {"records": [{
                "record_id": "rec_1",
                "fields": {
                    "系统订单号": "ORDER-1",
                    "运营": raw_operator,
                },
            }], "has_more": False}

    rows = FakeLark().list_records(FeishuResource("app", "table", "https://base"))

    assert rows[0].operator == "A"
```

另加一个非空对象缺少 `name`/`text` 的测试，断言抛出 `LarkCliError("invalid user field response")`。

- [ ] **Step 2: 运行人员读取测试并确认失败**

Run: `$env:PYTHONPATH='src'; .\.venv\Scripts\python.exe -m pytest tests/test_feishu.py::test_list_records_restores_user_field_name -q`

Expected: FAIL，因为当前代码对人员对象直接调用 `str()`。

- [ ] **Step 3: 实现最小人员读取解析**

在 `LarkCli` 中增加：

```python
@staticmethod
def _user_name(value) -> str:
    if value in (None, "", []):
        return ""
    if isinstance(value, list):
        value = value[0] if value else ""
    if isinstance(value, dict):
        name = value.get("name") or value.get("text")
        if name:
            return str(name)
    raise LarkCliError("invalid user field response")
```

在 `list_records()` 构造 `BaseRecord` 时用 `_user_name(f.get("运营"))` 替代 `str(...)`。

- [ ] **Step 4: 运行人员读取测试并确认通过**

Run: `$env:PYTHONPATH='src'; .\.venv\Scripts\python.exe -m pytest tests/test_feishu.py::test_list_records_restores_user_field_name tests/test_feishu.py::test_list_records_rejects_invalid_user_field_response -q`

Expected: PASS。

- [ ] **Step 5: 写人员字段 schema 与写入失败测试**

在 `tests/test_feishu.py` 增加真实 `LarkCli` + 捕获 runner 测试：

```python
import json

def test_create_base_defines_single_user_operator_field():
    calls = []
    def runner(args, **kwargs):
        calls.append(args)
        return Result(0, '{"ok":true,"data":{}}')
    LarkCli("lark-cli.cmd", runner=runner).create_base("base", "table")
    fields = json.loads(calls[0][calls[0].index("--fields") + 1])
    operator = next(field for field in fields if field["name"] == "运营")
    assert operator == {"name": "运营", "type": "user", "multiple": False}
```

再构造包含 create 和 update 的 `ChangeSet`，捕获 `record-upsert` 的 `--json`，断言两次“运营”均为 `[{"id": "ou_a"}]`。

- [ ] **Step 6: 运行 schema 与写入测试并确认失败**

Run: `$env:PYTHONPATH='src'; .\.venv\Scripts\python.exe -m pytest tests/test_feishu.py::test_create_base_defines_single_user_operator_field tests/test_feishu.py::test_apply_changes_writes_operator_open_ids -q`

Expected: FAIL，因为 schema 仍为 text 且写入值仍为姓名字符串。

- [ ] **Step 7: 实现人员 schema 与写入编码**

把 `create_base()` 的“运营”字段改为：

```python
{"name": "运营", "type": "user", "multiple": False}
```

把 `_fields` 改为接收映射并输出人员 CellValue：

```python
@staticmethod
def _fields(row: BaseRecord, operator_open_ids: dict[str, str]) -> dict:
    fields = {
        "系统订单号": row.order_code,
        "订单备注": row.description,
        "运营": [{"id": operator_open_ids[row.operator]}],
        # 保留现有其余字段
    }
    return fields
```

`apply_changes()` 新增 `operator_open_ids` 参数，并把映射传给所有 `_fields()` 调用。

- [ ] **Step 8: 写未映射整批零写入测试**

构造同时包含 create、update、delete 的 `ChangeSet`，其中一个新增记录运营为 `UNKNOWN`。runner 若被调用即记录调用。断言：

```python
with pytest.raises(LarkCliError, match=r"1 operator mapping\(s\) missing") as exc:
    lark.apply_changes(resource, changes, {"A": "ou_a"})
assert calls == []
assert "UNKNOWN" not in str(exc.value)
assert "ou_a" not in str(exc.value)
```

- [ ] **Step 9: 运行未映射测试并确认失败**

Run: `$env:PYTHONPATH='src'; .\.venv\Scripts\python.exe -m pytest tests/test_feishu.py::test_apply_changes_rejects_unmapped_operator_before_any_write -q`

Expected: FAIL，因为当前 `apply_changes()` 没有预检。

- [ ] **Step 10: 实现整批写前校验**

在 `apply_changes()` 的任何 `self.run()` 之前计算：

```python
write_rows = [*changes.create, *changes.update]
missing = {row.operator for row in write_rows if row.operator not in operator_open_ids}
if missing:
    raise LarkCliError(f"{len(missing)} operator mapping(s) missing")
```

之后才执行现有 create、update、delete 循环，确保未映射时连删除也不会发生。

- [ ] **Step 11: 运行飞书测试文件**

Run: `$env:PYTHONPATH='src'; .\.venv\Scripts\python.exe -m pytest tests/test_feishu.py -q`

Expected: PASS。

- [ ] **Step 12: 提交本任务**

```powershell
git add -- src/arrival_notification/lark_cli.py tests/test_feishu.py
git commit -m "feat: write operators as lark users"
```

---

### Task 3: 应用入口传递运营映射

**Files:**
- Modify: `src/arrival_notification/cli.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `cfg.operator_open_ids: dict[str, str]`
- Produces: `lark.apply_changes(resource, changes, cfg.operator_open_ids)`

- [ ] **Step 1: 写失败测试**

修改 `FakeLark.apply_changes()` 接收第三个参数并保存，随后在 `test_execute_logs_run_stages_and_aggregate_counts` 断言入口传入配置映射。把 `fake_config()` 的映射设为 `{"A": "ou_a"}`：

```python
def apply_changes(self, resource, changes, operator_open_ids):
    self.applied = changes
    self.operator_open_ids = operator_open_ids

assert lark.operator_open_ids == {"A": "ou_a"}
```

- [ ] **Step 2: 运行入口测试并确认失败**

Run: `$env:PYTHONPATH='src'; .\.venv\Scripts\python.exe -m pytest tests/test_cli.py::test_execute_logs_run_stages_and_aggregate_counts -q`

Expected: FAIL，提示 `apply_changes()` 缺少 `operator_open_ids` 参数。

- [ ] **Step 3: 写最小入口实现**

在 `execute()` 中改为：

```python
lark.apply_changes(resource, changes, cfg.operator_open_ids)
```

- [ ] **Step 4: 运行入口测试并确认通过**

Run: `$env:PYTHONPATH='src'; .\.venv\Scripts\python.exe -m pytest tests/test_cli.py::test_execute_logs_run_stages_and_aggregate_counts -q`

Expected: PASS。

- [ ] **Step 5: 运行完整测试套件**

Run: `$env:PYTHONPATH='src'; .\.venv\Scripts\python.exe -m pytest -q`

Expected: 全部 PASS，无 warning 或 error。

- [ ] **Step 6: 检查差异与隐私约束**

Run: `git diff --check`

Run: `git diff -- src/arrival_notification/config.py src/arrival_notification/lark_cli.py src/arrival_notification/cli.py tests/test_config.py tests/test_feishu.py tests/test_cli.py`

确认错误消息不含运营姓名、open_id、订单号或完整请求载荷，并确认没有改动用户已有的无关文件。

- [ ] **Step 7: 提交入口改动**

```powershell
git add -- src/arrival_notification/cli.py tests/test_cli.py
git commit -m "feat: pass operator mappings to base writes"
```
