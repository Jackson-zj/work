# 到货提醒

每日查询赛盒本地备库订单及仓库 `275` 的可用库存，按参与 SKU 默认 1:1 计算可组合数量，将数量大于 0 的订单同步到飞书多维表格，并发送运营私聊卡片和群汇总卡片。

## 初始化

1. 安装并初始化 `lark-cli`，在飞书开发者后台为机器人开启 Base、云文档权限管理和 IM 发消息所需权限。
2. 运行 `python -m pip install -e .`，将项目及 `arrival-notification` 命令安装到当前 Python 环境。
3. 运行 `powershell -ExecutionPolicy Bypass -File scripts/initialize.ps1`。
4. 编辑生成的 `.env`：填写赛盒 API Key、飞书应用凭据及 `FEISHU_WEBHOOK_URL`。
5. 编辑 `config.yaml` 的 `operators`，维护“赛盒建单人员名: 飞书 open_id”。
6. 再次运行初始化脚本。机器人会创建“到货提醒”多维表格，并给 `REPLACE_ME` 授予完全访问权限。

若需要核验当前网页登录用户，可运行 `lark-cli auth status --json --verify`。日常任务使用机器人身份，不依赖用户登录。

## 运营人员初始化

数据库增加 `operator` 字段后，需要对现有未完成订单执行一次初始化：

```powershell
arrival-notification init-operators --project-dir D:\workspace\Arrival_Notification
```

如果项目尚未安装，可以在项目目录中直接通过 Python 模块运行：

```powershell
$env:PYTHONPATH = "$PWD\src"
python -m arrival_notification.cli init-operators --project-dir "$PWD"
```

该命令会从赛盒订单详情回填建单人员 `ServiceAdminName`：配置中的人员写入本地订单库的 `operator` 字段，不在配置中的未完成订单从本地库删除。命令执行失败时不会写入部分结果，可以修复接口或配置问题后重新运行。初始化成功后无需重复执行，日常增量同步会继续维护 `operator` 并过滤配置外人员的订单。

## 运行与计划任务

单次运行：`powershell -ExecutionPolicy Bypass -File scripts/run.ps1`。

安装每日 09:00 任务：`powershell -ExecutionPolicy Bypass -File scripts/install-task.ps1 -At 09:00`。相同任务名重复安装会覆盖原任务，不产生重复项。

SQLite 和运行文件保存在 `runtime/`。备份时复制整个 `runtime` 目录；恢复时先停用计划任务，再还原目录。敏感配置不进入 Git。

## 业务规则

- 首次导入 `data/赛盒订单号去重汇总.xlsx`，订单号始终按文本保存。
- 增量同步从 `2026-07-30` 开始，只推进完整自然日。
- 同一订单的重复 SKU 会先合并正数需求量；零需求和负需求明细不参与计算。
- 所有参与 SKU 默认按 1:1 组合。可组合数量取参与 SKU 可用库存的最小值，需求数取参与 SKU 汇总需求量的最小值。多维表格按“可组合数量/需求数”展示，例如 `20/30`；不同订单独立测算，不跨订单扣减库存。
- 缺失或异常库存按 0 处理；可组合数量为 0 的订单不进入表格。
- 表格状态仅为“待处理、已处理”。“已处理”回写 SQLite 后不再查询。
- 可组合数量变为 0 且仍为“待处理”的表格记录会被删除。
- 每位运营每天最多收到一张卡片；群卡片汇总总量与私聊结果。
