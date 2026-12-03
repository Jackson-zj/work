# 库存调拨核验

每日任务按用户最新调整，每天北京时间 **11:30 和 17:00** 执行 `scripts/run-check.ps1`（2026-10-26 用户告知）。用户已自行修改 Windows 定时任务。

注意：`scripts/register-task.ps1` 是最初 16:00 版本的注册脚本，不代表当前实际计划；不要据此覆盖用户已调整的任务。下方查询命令中的名称也是原任务名称，若用户已改名，请以任务计划程序实际名称为准。

核验“已提交”“待确认”记录，补齐可唯一确认的系统 SKU 和两端库位；正常改为“待处理”，异常改为“待确认”。不提交实际调拨。人工字段冲突时保留原值，备注中的 `[库存核验]` 行由脚本维护。已有“待处理”申请计入来源仓库存占用。

查询出的调入库位与调出库位不一致时，也标记“待确认”，并在备注中记录两端库位；可唯一确认的查询值仍然补齐。该规则随现有每日任务生效，处理范围仍为“已提交”“待确认”。

## 手动执行

自定义 SKU 查询、匹配和库存占用统计会忽略首尾空白，避免复制粘贴带入空格造成误报；飞书中原始输入保持不变。

在本目录 PowerShell 中：

```powershell
# 只读预览
.\scripts\run-check.ps1 -DryRun
# 实际更新
.\scripts\run-check.ps1
# 查看任务及下次运行时间
Get-ScheduledTaskInfo -TaskName InventoryAllocation-DailyCheck-1600
# 测试
& 'C:\Users\admin\.cache\codex-runtimes\codex-primary-runtime\dependencies\node\bin\node.exe' --test tests/allocation.test.mjs
```

## 依赖与日志

- 复用 `D:\workspace\Local_Warehouse_Inventory_Summary` 的赛盒接口、配置和 `.env`；请保留该项目和当前 Node.js 运行时、lark-cli 安装及 bot 配置。
- 日志：`logs/allocation-check.log`，时间为北京时间。
- 快照：`work/`，包含本次读取内容、相关库存和拟写入内容，不含认证凭证。
- 接口失败时失败退出，不把网络错误写成业务异常；任务历史中的非零退出码表示失败。
- 使用当前用户交互式登录会话，不保存密码。电脑关机或未登录时不能运行；可用后补跑。任务禁止重叠运行。
- 进程被强制终止后可能留下 `work/allocation.lock`。先用文件内 PID 确认进程已结束，再移除该锁文件；不要在脚本运行中移除。
- 写入前检测并行修改，发现变化则跳过剩余记录并记入日志，下一次执行重试。飞书接口没有原子比较更新功能，检查与写入之间仍存在很短的并发窗口。
- 可在任务计划程序中禁用或修改任务；注册脚本检测到同名任务会停止，不覆盖已有任务。
