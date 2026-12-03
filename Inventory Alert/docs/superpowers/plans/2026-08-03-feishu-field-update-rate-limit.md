# 飞书字段更新限流恢复实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**目标：** 飞书旧版字段更新接口返回 `800004135` 时自动退避重试，使月份迁移可继续完成。

**架构：** 复用 `FeishuBaseClient._request()` 现有的三次重试与 1 秒、2 秒退避机制，仅扩展临时业务错误集合。通过 HTTP mock 验证成功重试、耗尽重试和永久错误不重试，不访问真实飞书环境。

**技术栈：** Python 3、httpx、pytest、pytest-httpx。

## 全局约束

- 不迁移 Base API 版本，不改变月份迁移数据模型。
- 不在日志和异常中暴露请求体、响应体、凭证、资源 token 或字段值。
- 自动验证不得执行真实飞书写操作。

---

### Task 1：增加限流回归测试并实现最小修复

**文件：**
- 修改：`tests/test_feishu_base.py`
- 修改：`app/feishu_base.py:35`

**接口：**
- 使用现有 `FeishuBaseClient._request(method, path, **kwargs)`。
- 扩展现有 `TRANSIENT_FEISHU_CODES: frozenset[int]`。

- [ ] **Step 1：编写失败测试**

在 `tests/test_feishu_base.py` 增加两个测试：模拟 `fields.update` 首次限流后成功，
断言调用两次且等待 `[1.0]`；模拟连续三次限流，断言异常包含
`operation=fields.update code=800004135` 和 `retries_exhausted`，等待为
`[1.0, 2.0]`。

- [ ] **Step 2：确认测试先失败**

运行：

```powershell
& .\.venv\Scripts\python.exe -m pytest tests/test_feishu_base.py -k "field_update_rate_limit" -v -p no:cacheprovider
```

预期：测试因 `800004135` 尚未被识别为临时错误而失败。

- [ ] **Step 3：实现最小修改**

将常量改为：

```python
TRANSIENT_FEISHU_CODES = frozenset({99991400, 800004135})
```

- [ ] **Step 4：执行专项与完整验证**

```powershell
& .\.venv\Scripts\python.exe -m pytest tests/test_feishu_base.py -v -p no:cacheprovider
& .\.venv\Scripts\python.exe -m pytest -v -p no:cacheprovider
```

预期：全部测试通过，且无真实飞书请求。

- [ ] **Step 5：检查差异并提交**

```powershell
git diff --check
git diff -- app/feishu_base.py tests/test_feishu_base.py
git add app/feishu_base.py tests/test_feishu_base.py
git commit -m "fix: retry Feishu field update rate limits"
```

### Task 2：调整二部标题并补齐一部投递统计

**文件：**
- 修改：`tests/test_notifier.py`
- 修改：`tests/test_multi_department.py`
- 修改：`app/notifier.py`
- 修改：`app/multi_department.py`

**接口：**
- `build_department1_summary_card(de_count, uk_count, url, report)`
- `FeishuNotifier.send_department1_summary(de_count, uk_count, url, report)`

- [ ] **Step 1：编写失败测试**

断言二部卡片标题为“二部库存预警日报”；断言一部卡片包含两行指标，第二行为
应通知运营、实际尝试、私聊成功、私聊失败；断言多部门主流程把
`department1_report` 传给一部汇总发送方法。

- [ ] **Step 2：确认测试先失败**

```powershell
& .\.venv\Scripts\python.exe -m pytest tests/test_notifier.py tests/test_multi_department.py -q -p no:cacheprovider
```

- [ ] **Step 3：实现最小修改**

修改卡片构造函数、发送方法和主流程参数传递；一部卡片使用两个 `column_set`，
成功数字为绿色、失败数字为红色。

- [ ] **Step 4：验证**

```powershell
& .\.venv\Scripts\python.exe -m pytest tests/test_notifier.py tests/test_multi_department.py -q -p no:cacheprovider
& .\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
```

- [ ] **Step 5：检查差异并提交**

```powershell
git diff --check
git add app/notifier.py app/multi_department.py tests/test_notifier.py tests/test_multi_department.py
git commit -m "feat: add department delivery metrics to daily cards"
```
