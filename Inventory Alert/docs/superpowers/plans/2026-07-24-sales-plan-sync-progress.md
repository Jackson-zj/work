# Sales Plan Sync Progress Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为金山文档销售计划同步增加实时阶段进度、阶段耗时和可轮转的持久日志。

**Architecture:** 新建独立的进度报告组件，统一处理阶段计时与交互式渲染。浏览器下载器和同步服务通过可选报告器上报阶段，CLI 配置控制台与轮转文件日志。

**Tech Stack:** Python 3、标准库 `logging`、`RotatingFileHandler`、线程计时、pytest。

## Global Constraints

- 下载阶段只显示不确定进度，不展示百分比。
- 文件日志路径为 `logs/sales_plan_sync.log`，单文件 5 MB，保留 5 份。
- 非交互式运行使用逐行日志，不写终端控制字符。
- 不记录账号、Cookie、浏览器存储或 `.env` 敏感值。
- 保持现有同步结果、超时设置与退出码语义。

---

### Task 1: 进度报告组件

**Files:**
- Create: `app/sync_progress.py`
- Create: `tests/test_sync_progress.py`

**Interfaces:**
- Produces: `SyncProgress`, 提供 `stage(name)` 上下文管理器与 `finish()`。
- Consumes: 可注入时钟、输出流和交互状态，保证计时与渲染可测试。

- [ ] 编写失败测试，覆盖阶段开始/完成/失败、阶段耗时、总耗时、交互式动态输出和非交互式逐行输出。
- [ ] 运行 `.\.venv\Scripts\python.exe -m pytest tests/test_sync_progress.py -v`，确认因组件不存在而失败。
- [ ] 实现最小进度报告器：交互式终端后台刷新旋转进度，普通终端输出阶段日志，异常时可靠停止刷新线程。
- [ ] 重跑同一测试文件，确认全部通过。
- [ ] 提交 `feat: add sync progress reporting`。

### Task 2: 浏览器下载与数据发布阶段埋点

**Files:**
- Modify: `app/kdocs_browser.py`
- Modify: `app/sales_plan_sync.py`
- Modify: `tests/test_kdocs_browser.py`
- Modify: `tests/test_sales_plan_sync.py`

**Interfaces:**
- `KDocsBrowserDownloader(..., progress=None)` 接收可选 `SyncProgress`。
- `sync_sales_plan(..., progress=None)` 接收同一报告器。

- [ ] 编写失败测试，断言浏览器和发布流程按设计顺序上报各阶段，并在异常时标记正确失败阶段。
- [ ] 运行两个相关测试文件，确认新增断言失败。
- [ ] 在启动浏览器、打开文档、触发下载、保存文件、Excel 校验、备份、发布和回执写入边界接入报告器；未传报告器时维持当前行为。
- [ ] 重跑相关测试，确认通过。
- [ ] 提交 `feat: report sales plan sync stages`。

### Task 3: CLI 日志配置与端到端接线

**Files:**
- Modify: `app/sync_sales_plan.py`
- Modify: `tests/test_sync_sales_plan.py`
- Modify: `README.md`

**Interfaces:**
- Produces: `configure_sync_logging(log_path)`，配置控制台和 5 MB × 5 的轮转文件处理器。
- CLI 创建一个报告器并传入下载器与同步服务。

- [ ] 编写失败测试，覆盖日志目录创建、轮转参数、同一报告器贯穿调用链、成功总耗时与失败堆栈。
- [ ] 运行 `.\.venv\Scripts\python.exe -m pytest tests/test_sync_sales_plan.py -v`，确认新增测试失败。
- [ ] 实现日志配置和 CLI 接线，确保重复调用不会叠加处理器；日志初始化失败返回非零。
- [ ] 更新 README，说明控制台进度、日志位置、轮转规则及计划任务排障方式。
- [ ] 重跑 CLI 测试，确认通过。
- [ ] 提交 `feat: persist sales plan sync progress logs`。

### Task 4: 完整验证

**Files:**
- Verify: `app/`
- Verify: `tests/`

- [ ] 运行 `.\.venv\Scripts\python.exe -m pytest -v -p no:cacheprovider`，确认完整测试套件零失败。
- [ ] 手动运行 `.\scripts\sync_sales_plan.ps1`，确认控制台持续显示阶段与耗时。
- [ ] 检查 `logs/sales_plan_sync.log`、`data/sales_plan_sync.json` 和目标 Excel 的更新时间，确认日志、回执和文件发布一致。
- [ ] 检查 `git diff --check` 与 `git status --short`，确认没有格式错误或意外文件。
