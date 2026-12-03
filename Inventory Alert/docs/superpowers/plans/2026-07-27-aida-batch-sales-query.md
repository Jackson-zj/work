# AIDA Batch Sales Query Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将 AIDA 当月销量查询改为默认每批 200 个 ASIN，分页读取后按 `asin[0].asin` 精确匹配销量。

**Architecture:** `Settings` 提供可调的正整数批次大小；`AidaSalesClient` 负责 ASIN 初始化、分批、分页、匹配和严格解析。未匹配 ASIN 保持为零，空占位行和无关 ASIN 被忽略，接口及有效匹配数据异常继续让任务失败。

**Tech Stack:** Python 3.11、httpx、pytest、python-dotenv

## Global Constraints

- 默认批次大小为 `200`，通过 `AIDA_SALES_BATCH_SIZE` 调小或调大。
- 请求使用 `batchSearchWord`，不再使用 `searchWord`。
- 有效行从 `data.data.list[].asin[0].asin` 读取 ASIN，从 `saleNum.saleNum` 读取销量。
- `index=null` 跳过；未匹配 ASIN 为 `0`；重复有效匹配报错。
- 不自动拆分失败批次，不改变库存缺口、Base 同步或通知行为。

---

### Task 1: 批次大小配置

**Files:**
- Modify: `.env.example`
- Modify: `app/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces: `Settings.aida_sales_batch_size: int`，默认 `200`。

- [ ] **Step 1: 写失败测试**

在 `tests/test_config.py` 覆盖默认值、自定义值和非正整数：

```python
assert Settings.from_env().aida_sales_batch_size == 200
monkeypatch.setenv("AIDA_SALES_BATCH_SIZE", "50")
assert Settings.from_env().aida_sales_batch_size == 50

for invalid in ("0", "-1", "abc"):
    monkeypatch.setenv("AIDA_SALES_BATCH_SIZE", invalid)
    with pytest.raises(ConfigurationError, match="AIDA_SALES_BATCH_SIZE"):
        Settings.from_env()
```

- [ ] **Step 2: 验证测试先失败**

Run: `pytest tests/test_config.py -q`

Expected: FAIL，提示缺少 `aida_sales_batch_size` 或未校验环境变量。

- [ ] **Step 3: 最小实现**

在 `Settings` 添加：

```python
aida_sales_batch_size: int = 200
```

`from_env()` 读取 `AIDA_SALES_BATCH_SIZE`，转换为整数并拒绝小于 1 的值；在 `.env.example` 增加：

```dotenv
AIDA_SALES_BATCH_SIZE=200
```

- [ ] **Step 4: 验证并提交**

Run: `pytest tests/test_config.py -q`

Expected: PASS

```bash
git add .env.example app/config.py tests/test_config.py
git commit -m "feat: configure AIDA sales batch size"
```

---

### Task 2: 批量、分页与精确匹配

**Files:**
- Modify: `app/aida_sales_client.py`
- Rewrite relevant tests: `tests/test_aida_sales_client.py`

**Interfaces:**
- Consumes: `Settings.aida_sales_batch_size: int`
- Preserves: `AidaSalesClient.get_current_month_sales(asins, now) -> dict[str, Decimal]`
- Adds private helpers for batching and page parsing; no new public API.

- [ ] **Step 1: 写批量请求和匹配失败测试**

更新 `tests/test_aida_sales_client.py`，断言：

```python
body = json.loads(request.content)
assert body["input"]["batchSearchWord"] == ["B001", "B002"]
assert "searchWord" not in body["input"]
assert body["input"]["current"] == 1
assert body["input"]["pageSize"] == 200
assert result == {"B001": Decimal("12"), "B002": Decimal("0")}
```

响应样本必须乱序，并同时包含：

```python
{"index": None, "asin": None, "saleNum": None}
{"index": 1, "asin": [{"asin": "B001"}], "saleNum": {"saleNum": 12}}
{"index": 2, "asin": [{"asin": "UNREQUESTED"}], "saleNum": {"saleNum": 99}}
```

- [ ] **Step 2: 写拆批、分页和错误失败测试**

使用测试批次大小 `2`，传入 3 个 ASIN，断言拆成两批；第一批返回：

```python
{
    "data": {
        "data": {
            "list": [...],
            "pagination": {"current": 1, "pageSize": 2, "total": 3},
        }
    }
}
```

并断言继续发送 `current=2`。另外覆盖重复有效 ASIN、匹配行缺少 `asin[0].asin`、非法 `saleNum.saleNum`、非法分页结构和 HTTP 错误均抛出 `AidaSalesApiError`，错误文本不得包含 Token 或上游响应正文。

- [ ] **Step 3: 验证测试先失败**

Run: `pytest tests/test_aida_sales_client.py -q`

Expected: FAIL，现有代码仍逐个发送 `searchWord` 且只读取第一行。

- [ ] **Step 4: 实现最小批量客户端**

将所有规范化 ASIN 先初始化为零：

```python
result = {asin: Decimal("0") for asin in normalized_asins}
for batch in self._batches(
    normalized_asins, self.settings.aida_sales_batch_size
):
    self._load_batch_sales(batch, start, end, result)
return result
```

批量请求的核心字段为：

```python
"batchQuery": "asin",
"batchSearchWord": batch,
"current": current,
"pageSize": self.settings.aida_sales_batch_size,
```

遍历 `payload["data"]["data"]["list"]`：跳过 `index is None`，规范化 `row["asin"][0]["asin"]`，忽略不属于本批的 ASIN；匹配项使用 `normalize_decimal(row["saleNum"]["saleNum"])`。用 `seen` 集合拒绝跨页重复匹配。依据 `pagination.current * pagination.pageSize >= pagination.total` 结束，否则递增页码；空列表立即结束。

- [ ] **Step 5: 验证并提交**

Run: `pytest tests/test_aida_sales_client.py tests/test_config.py -q`

Expected: PASS

```bash
git add app/aida_sales_client.py tests/test_aida_sales_client.py
git commit -m "feat: batch AIDA current month sales queries"
```

---

### Task 3: 文档与回归验证

**Files:**
- Modify: `README.md`

**Interfaces:**
- Documents: `AIDA_SALES_BATCH_SIZE=200`、批量匹配规则和零销量规则。

- [ ] **Step 1: 更新使用说明**

将 README 的逐个查询说明改为：默认每批 200 个 ASIN，按 `asin[0].asin` 精确匹配；`index=null` 或未匹配结果销量为零；有效匹配数据非法及接口错误仍使任务失败。

- [ ] **Step 2: 运行完整验证**

Run: `pytest -q`

Expected: 全部测试通过。

Run: `git diff --check`

Expected: 无输出。

- [ ] **Step 3: 提交文档**

```bash
git add README.md
git commit -m "docs: describe AIDA batch sales queries"
```
