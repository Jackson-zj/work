# 脚本执行日志 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为初始化和日常运行命令增加控制台与轮转文件日志，输出安全的阶段进度、聚合数量、耗时和异常上下文。

**Architecture:** `cli.py` 提供幂等的日志配置函数，并在 `execute()` 编排边界记录阶段与聚合结果。业务模块不记录请求载荷或敏感标识，也不改变现有返回值和通知行为。

**Tech Stack:** Python 3.11、标准库 `logging`/`RotatingFileHandler`、pytest

## Global Constraints

- 同时输出到控制台和 `runtime/arrival-notification.log`。
- 单文件最大 5 MB，保留 3 个历史文件，UTF-8 编码。
- 不记录凭证、Webhook、open_id、令牌、请求载荷、逐订单或逐 SKU 明细。
- `init` 和 `run` 的成功返回码保持 0，失败返回码保持 1。
- 不改变计划任务、通知逻辑或业务统计口径。

---

### Task 1: 配置控制台与轮转文件日志

**Files:**
- Modify: `src/arrival_notification/cli.py`
- Create: `tests/test_cli.py`

**Interfaces:**
- Produces: `configure_logging(project_dir: Path) -> logging.Logger`
- Consumes: 项目目录；日志文件固定为 `<project_dir>/runtime/arrival-notification.log`

- [ ] **Step 1: 写日志配置失败测试**

```python
def test_configure_logging_adds_console_and_rotating_file_handlers(tmp_path):
    logger = configure_logging(tmp_path)
    file_handlers = [item for item in logger.handlers if isinstance(item, RotatingFileHandler)]
    stream_handlers = [item for item in logger.handlers
                       if isinstance(item, logging.StreamHandler)
                       and not isinstance(item, RotatingFileHandler)]
    assert len(file_handlers) == 1
    assert len(stream_handlers) == 1
    assert file_handlers[0].baseFilename == str(tmp_path / "runtime" / "arrival-notification.log")
    assert file_handlers[0].maxBytes == 5 * 1024 * 1024
    assert file_handlers[0].backupCount == 3
```

再调用两次 `configure_logging(tmp_path)`，断言仍只有两个处理器，证明配置幂等。

- [ ] **Step 2: 运行测试并确认函数缺失失败**

Run: `$env:PYTHONPATH='src'; python -m pytest tests/test_cli.py -q`

Expected: FAIL，无法从 `arrival_notification.cli` 导入 `configure_logging`。

- [ ] **Step 3: 实现日志配置**

在 `cli.py` 中增加命名 logger `arrival_notification`，关闭向 root logger 传播；创建 `runtime` 目录；添加一个标准错误流处理器和一个 `RotatingFileHandler(maxBytes=5*1024*1024, backupCount=3, encoding="utf-8")`；统一格式为 `%(asctime)s %(levelname)s %(message)s`。用处理器上的私有标记或 logger 初始化标记避免重复添加。

- [ ] **Step 4: 运行日志配置测试**

Run: `$env:PYTHONPATH='src'; python -m pytest tests/test_cli.py -q`

Expected: PASS，日志文件路径、轮转参数和幂等性均正确。

- [ ] **Step 5: 提交日志基础设施**

```powershell
git add src/arrival_notification/cli.py tests/test_cli.py
git commit -m "feat: configure rotating execution logs"
```

---

### Task 2: 记录运行阶段、统计与异常

**Files:**
- Modify: `src/arrival_notification/cli.py`
- Modify: `tests/test_cli.py`

**Interfaces:**
- Modify: `execute(project_dir: Path, initialize_only: bool = False, logger: logging.Logger | None = None) -> int`
- `main()` 调用 `configure_logging()` 后把 logger 传入 `execute()`

- [ ] **Step 1: 写正常阶段失败测试**

使用 `monkeypatch` 将 `AppConfig.load`、`Repository`、`LarkCli`、`SaiheClient`、`sync_complete_days`、`evaluate_pending_orders`、`plan_base_changes`、`notify_operators` 和 `send_group_summary` 替换为受控替身；用 `caplog` 或内存 handler 捕获消息。返回固定统计：Excel 8 条、同步新发现 2 条、待检查 10 条、库存满足 8 条、表格变更新增 8/更新 0/删除 0、待处理 8、运营 3、尝试 3、成功 3、失败 0。

断言日志包含以下聚合消息：

```python
assert "Excel 初始订单读取完成 count=8" in text
assert "历史订单同步完成 discovered=2" in text
assert "待检查订单 count=10" in text
assert "库存条件满足 ready=8" in text
assert "表格变更计划 create=8 update=0 delete=0" in text
assert "提醒统计 total=8 operators=3 attempted=3 succeeded=3 failed=0" in text
assert "执行成功" in text
```

- [ ] **Step 2: 写初始化与异常失败测试**

初始化测试断言资源准备完成和成功耗时存在，并断言未调用订单同步与通知。异常测试让 `sync_complete_days` 抛出 `RuntimeError("offline")`，断言日志包含 `stage=sync_orders`、异常堆栈和 `offline`，同时不得包含配置替身中的 `client-secret-value`、`https://secret-webhook` 或 `ou_secret`。

- [ ] **Step 3: 运行新增测试并确认缺少阶段日志而失败**

Run: `$env:PYTHONPATH='src'; python -m pytest tests/test_cli.py -q`

Expected: FAIL，捕获文本中缺少阶段与统计消息。

- [ ] **Step 4: 实现阶段日志**

在 `execute()` 中用 `time.perf_counter()` 计时并维护 `stage` 字符串。在每个外部操作前更新阶段，成功后记录聚合数量；保存 `sync_complete_days()` 返回值、`pending_order_codes()`、`plan_base_changes()` 和 `NotificationStats` 的现有结果用于日志。异常时：

```python
except Exception:
    logger.exception("执行失败 stage=%s elapsed=%.2fs", stage, time.perf_counter() - started)
    raise
```

成功时记录 `执行成功 command=run|init elapsed=...s`。日志消息只拼接计数、模式、阶段和耗时。

- [ ] **Step 5: 调整顶层错误输出**

`main()` 在解析项目目录后立即调用 `configure_logging()`；异常仍向标准错误打印 `ERROR: <message>` 并返回 1。若文件 handler 创建失败，回退到仅控制台 logger，并输出一条不含配置数据的 warning。

- [ ] **Step 6: 运行日志测试与完整验证**

```powershell
$env:PYTHONPATH='src'
python -m pytest tests/test_cli.py -q
python -m pytest -q
python -m compileall -q src
git diff --check
```

Expected: 所有测试通过、源码编译成功、无空白错误，测试日志中不出现敏感测试值。

- [ ] **Step 7: 提交执行阶段日志**

```powershell
git add src/arrival_notification/cli.py tests/test_cli.py
git commit -m "feat: log arrival notification execution stages"
```
