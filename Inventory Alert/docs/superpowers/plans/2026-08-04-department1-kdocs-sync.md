# 运营一部金山计划表同步实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让现有计划表同步任务同时同步运营二部和运营一部，并要求两份当天有效回执后才运行库存任务。

**Architecture:** 用不可变同步目标配置描述两份计划表，入口按顺序为每个目标创建下载器并复用现有原子发布服务。发布服务接收目标专用校验函数；库存主流程在外部调用前分别校验两份正式文件和回执。

**Tech Stack:** Python 3.11+、dataclasses、openpyxl、pytest、PowerShell、Microsoft Edge/Playwright CDP。

## Global Constraints

- 一部分享链接为 `https://www.kdocs.cn/l/cgTeXrcwOwIj`。
- 二部和一部必须当天都同步成功且回执有效，库存任务才允许运行。
- 任一同步失败时不回退旧文件；不引入跨文件发布回滚。
- 两份文件复用同一个 Edge 登录配置、下载超时和无头模式。
- 不改变 DE/UK 读取、销量、库存计算、飞书表和通知逻辑。
- 真实 `.env`、浏览器资料、下载文件和回执不得提交 Git。

---

### Task 1: 双计划表配置

**Files:**
- Modify: `app/config.py`
- Modify: `.env.example`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces: `Settings.department1_kdocs_share_url: str`
- Produces: `Settings.department1_sales_plan_sync_receipt_path: Path`

- [ ] **Step 1: 写失败测试**

在 `tests/test_config.py` 的有效环境变量中加入
`DEPARTMENT1_KDOCS_SHARE_URL=https://www.kdocs.cn/l/cgTeXrcwOwIj`，并断言：

```python
assert value.department1_kdocs_share_url == "https://www.kdocs.cn/l/cgTeXrcwOwIj"
assert value.department1_sales_plan_sync_receipt_path.as_posix() == (
    "data/department1_sales_plan_sync.json"
)
```

再增加浏览器模式缺少一部链接时抛出 `ConfigurationError` 的测试。

- [ ] **Step 2: 验证测试按预期失败**

Run: `pytest tests/test_config.py -v`
Expected: FAIL，原因是 `Settings` 尚无新增属性或未校验链接。

- [ ] **Step 3: 最小实现**

在 `Settings` 增加两个字段，从环境变量读取；`SALES_PLAN_SOURCE=kdocs_browser` 时显式校验
`KDOCS_SHARE_URL` 和 `DEPARTMENT1_KDOCS_SHARE_URL` 非空。在 `.env.example` 增加新增配置及默认路径。

- [ ] **Step 4: 验证测试通过**

Run: `pytest tests/test_config.py -v`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add app/config.py tests/test_config.py .env.example
git commit -m "feat: configure department1 kdocs sync"
```

### Task 2: 部门专用工作簿校验

**Files:**
- Modify: `app/sales_plan_sync.py`
- Test: `tests/test_sales_plan_sync.py`

**Interfaces:**
- Produces: `sync_sales_plan(..., validator: Callable[[Path], object] | None = None) -> SyncResult`
- Consumes: 校验器成功时返回任意值，失败时抛出异常。

- [ ] **Step 1: 写失败测试**

增加测试，传入记录路径的 `validator`，断言同步调用它并成功发布；再传入抛异常的校验器，
断言正式文件保持不变且没有回执。

```python
validated = []
sync_sales_plan(..., validator=lambda path: validated.append(path))
assert len(validated) == 1
```

- [ ] **Step 2: 验证测试按预期失败**

Run: `pytest tests/test_sales_plan_sync.py -v`
Expected: FAIL，原因是 `sync_sales_plan` 不接受 `validator`。

- [ ] **Step 3: 最小实现**

给 `sync_sales_plan` 增加可选 `validator` 参数；默认值保持现有
`KingsoftWorkbookReader().load_sales_plan` 行为，在发布前对临时文件调用选定校验器。

- [ ] **Step 4: 验证测试通过**

Run: `pytest tests/test_sales_plan_sync.py -v`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add app/sales_plan_sync.py tests/test_sales_plan_sync.py
git commit -m "refactor: support plan-specific sync validation"
```

### Task 3: 同步入口处理二部和一部

**Files:**
- Modify: `app/sync_sales_plan.py`
- Test: `tests/test_sync_sales_plan.py`

**Interfaces:**
- Produces: `SalesPlanSyncTarget(name, source_url, destination, receipt_path, validator)`
- Produces: `build_sync_targets(settings: Settings, now: datetime) -> tuple[SalesPlanSyncTarget, ...]`
- `run_sync` 返回 `True` 仅当所有目标均完成。

- [ ] **Step 1: 写失败测试**

扩展 `SyncService` 记录两次调用，构造二部和一部路径、链接与回执，断言顺序及参数准确；
增加第二次调用失败时 `run_sync` 返回 `False` 的测试。

```python
assert [call[4] for call in service.calls] == [
    config.kdocs_share_url,
    config.department1_kdocs_share_url,
]
```

测试一部校验器使用 `SalesPlanSource` 分别读取 `总DE` 和 `总UK` 的
`预估单量-终版` 分组。

- [ ] **Step 2: 验证测试按预期失败**

Run: `pytest tests/test_sync_sales_plan.py -v`
Expected: FAIL，现有入口只调用一次同步服务。

- [ ] **Step 3: 最小实现**

增加同步目标数据类和构建函数。二部沿用默认校验；一部校验器用
`KingsoftWorkbookReader.load_source` 对 `department1_de`/`DE`/`总DE` 和
`department1_uk`/`UK`/`总UK` 两个来源校验。循环中为每个目标创建
`KDocsBrowserDownloader` 并调用同步服务；任一异常立即返回 `False`。

- [ ] **Step 4: 验证测试通过**

Run: `pytest tests/test_sync_sales_plan.py tests/test_sales_plan_sync.py -v`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add app/sync_sales_plan.py tests/test_sync_sales_plan.py
git commit -m "feat: sync both department sales plans"
```

### Task 4: 双回执库存门禁

**Files:**
- Modify: `app/multi_department.py`
- Test: `tests/test_multi_department.py`

**Interfaces:**
- Consumes: `Settings.sales_plan_sync_receipt_path` 与
  `Settings.department1_sales_plan_sync_receipt_path`。

- [ ] **Step 1: 写失败测试**

在浏览器来源测试中注入/替换 `require_fresh_sales_plan`，断言在 reader、赛盒及飞书调用前
按二部、一部顺序校验两组 `(receipt_path, file_path)`；增加第二份失败后 reader 未调用的测试。

- [ ] **Step 2: 验证测试按预期失败**

Run: `pytest tests/test_multi_department.py -v`
Expected: FAIL，只发生一次二部回执校验。

- [ ] **Step 3: 最小实现**

在 `run_multi_department` 的现有浏览器来源门禁中追加一部
`require_fresh_sales_plan` 调用，位置保持在计划读取及所有业务外部调用之前。

- [ ] **Step 4: 验证测试通过**

Run: `pytest tests/test_multi_department.py tests/test_main.py -v`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add app/multi_department.py tests/test_multi_department.py
git commit -m "feat: require both sales plan sync receipts"
```

### Task 5: 运维文档与完整回归

**Files:**
- Modify: `README.md`
- Modify: `docs/superpowers/plans/2026-08-04-department1-kdocs-sync.md`

**Interfaces:**
- Documents: 双链接、双回执、严格失败策略、登录和手工验证步骤。

- [ ] **Step 1: 更新 README**

将金山同步章节改为同时说明二部和一部，列出
`DEPARTMENT1_KDOCS_SHARE_URL`、`DEPARTMENT1_SALES_PLAN_SYNC_RECEIPT_PATH`，并删除“一部后续再接入”的过时描述。

- [ ] **Step 2: 运行静态与聚焦验证**

Run: `python -m compileall app tests`
Expected: exit 0。

Run: `pytest tests/test_config.py tests/test_sales_plan_sync.py tests/test_sync_sales_plan.py tests/test_multi_department.py tests/test_main.py -v`
Expected: PASS。

- [ ] **Step 3: 运行完整测试套件**

Run: `pytest -v`
Expected: PASS，且无错误或新增警告。

- [ ] **Step 4: 检查变更范围**

Run: `git diff --check`
Expected: 无输出，exit 0。确认没有 `.env`、Excel、回执、日志或浏览器资料进入变更。

- [ ] **Step 5: 提交**

```bash
git add README.md docs/superpowers/plans/2026-08-04-department1-kdocs-sync.md
git commit -m "docs: document dual sales plan sync"
```
