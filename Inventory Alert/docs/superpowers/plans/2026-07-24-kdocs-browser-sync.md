# 金山文档浏览器自动同步实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**目标：** 每天 `08:40` 复用专用 Edge 登录会话下载并校验金山计划表，只有当日同步成功的文件才能被 `09:00` 库存预警使用。

**架构：** 浏览器适配器只负责取得本次下载；同步服务负责校验、备份、原子替换和写入同步凭证；库存入口使用独立的新鲜度检查器，在任何外部业务调用前阻止旧文件运行。

**技术栈：** Python 3.11、Playwright Python、已安装的 Microsoft Edge、openpyxl、pytest、PowerShell、Windows 任务计划程序。

## 全局约束

- 浏览器资料固定保存在 `%LOCALAPPDATA%\InventoryAlert\KDocsProfile`，不得进入项目或 Git。
- 不保存账号密码，不导出或记录 Cookie，不自动处理验证码。
- 下载最长等待 900 秒。
- 下载失败或文件校验失败时不得替换正式计划表。
- 库存任务不得使用缺少当日有效同步凭证的文件。
- 实施遵循测试先行，每个行为先看到对应测试按预期失败。

---

### 任务 1：配置与同步凭证

**文件：**

- 修改：`app/config.py`
- 新建：`app/sales_plan_freshness.py`
- 修改：`.env.example`
- 修改：`.gitignore`
- 修改：`tests/test_config.py`
- 新建：`tests/test_sales_plan_freshness.py`

**核心内容：**

- [ ] 增加分享链接、Edge 路径、浏览器资料目录、凭证路径、900 秒超时和隐藏模式配置。
- [ ] 定义同步凭证的原子写入、解析和校验接口。
- [ ] 校验北京时间日期、正式路径、文件大小和 SHA-256。
- [ ] 覆盖有效凭证、缺失、过期、路径不匹配、大小不匹配、摘要不匹配和损坏 JSON。
- [ ] 确保浏览器资料目录及同步临时文件不会被 Git 跟踪。

**验证：**

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_config.py tests/test_sales_plan_freshness.py -v
```

预期：全部通过。

---

### 任务 2：计划表校验与原子发布

**文件：**

- 新建：`app/sales_plan_sync.py`
- 新建：`tests/test_sales_plan_sync.py`

**核心内容：**

- [ ] 建立不依赖真实浏览器的同步编排接口，下载器通过依赖注入提供。
- [ ] 使用临时文件接收下载，并复用现有计划表读取规则完成业务校验。
- [ ] 校验通过后只保留一个备份，原子替换正式文件并写入同步凭证。
- [ ] 覆盖成功发布、损坏文件、缺少“总表”、缺少“运营目标”、下载异常和发布异常。
- [ ] 证明所有失败路径均保持正式文件不变，且不会生成有效凭证。

**验证：**

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_sales_plan_sync.py tests/test_kingsoft_reader.py -v
```

预期：全部通过。

---

### 任务 3：Edge 浏览器下载适配器

**文件：**

- 新建：`app/kdocs_browser.py`
- 新建：`tests/test_kdocs_browser.py`
- 修改：`pyproject.toml`

**核心内容：**

- [ ] 增加 Playwright Python 依赖，并指定使用系统已安装的 Microsoft Edge。
- [ ] 使用专用持久化资料目录复用登录状态。
- [ ] 检测登录失效并返回可操作的错误。
- [ ] 处理“临时取消冻结”和“普通下载”弹窗。
- [ ] 通过本次浏览器下载事件保存临时文件，不扫描默认下载目录，不选择 `(1)` 后缀文件。
- [ ] 为页面元素识别、登录失效、下载未开始和 900 秒超时编写隔离测试。

**验证：**

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_kdocs_browser.py -v
```

预期：全部通过，测试不访问真实金山文档。

---

### 任务 4：同步命令与库存任务新鲜度门禁

**文件：**

- 修改：`app/main.py`
- 新建：`app/sync_sales_plan.py`
- 修改：`tests/test_main.py`
- 新建：`tests/test_sync_sales_plan.py`

**核心内容：**

- [ ] 增加可供脚本调用的同步命令入口，成功返回 `0`，配置错误、登录失效、下载失败或校验失败返回非零值。
- [ ] 在库存任务读取计划表及调用赛盒、飞书之前执行同步凭证检查。
- [ ] 将新鲜度失败纳入现有任务失败通知和安全日志。
- [ ] 覆盖当日有效凭证继续运行，以及各种无效凭证在所有外部调用前终止。

**验证：**

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_main.py tests/test_sync_sales_plan.py -v
```

预期：全部通过。

---

### 任务 5：PowerShell 入口与运维文档

**文件：**

- 新建：`scripts/sync_sales_plan.ps1`
- 新建：`scripts/open_kdocs_login.ps1`
- 修改：`scripts/run_inventory_alert.ps1`
- 修改：`README.md`

**核心内容：**

- [ ] 自动同步脚本在项目虚拟环境中运行同步命令并保留退出码。
- [ ] 登录脚本以可见模式启动专用 Edge 资料目录，供人工重新登录和诊断。
- [ ] 库存入口保留原执行方式，并明确其新鲜度门禁要求。
- [ ] 文档说明 `08:40` 同步任务和 `09:00` 库存任务的创建参数、运行用户及失败恢复步骤。
- [ ] 文档明确现有 `(1)` 文件不会被删除，也不会作为自动同步输入。

**验证：**

```powershell
.\scripts\open_kdocs_login.ps1
.\scripts\sync_sales_plan.ps1
```

预期：登录脚本打开专用 Edge；同步脚本下载并发布正式文件，返回退出码 `0`。

---

### 任务 6：全量回归与真实联调

**文件：** 无新增或修改文件。

**核心内容：**

- [ ] 运行完整测试套件。
- [ ] 检查 Git 差异中没有浏览器资料、Cookie、下载文件、数据库或密钥。
- [ ] 使用已登录的专用 Edge 会话完成一次约 100 MB 的真实下载。
- [ ] 确认正式文件、单一备份和同步凭证符合设计。
- [ ] 模拟无效凭证，确认库存任务在外部调用前停止。
- [ ] 恢复有效同步后执行一次库存任务并记录退出结果。

**验证：**

```powershell
.\.venv\Scripts\python.exe -m pytest -v -p no:cacheprovider
git status --short
```

预期：测试全部通过；Git 状态只包含本功能有意修改的源代码、测试和文档。
