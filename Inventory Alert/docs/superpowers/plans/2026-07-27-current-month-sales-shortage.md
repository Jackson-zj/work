# Current Month Sales Shortage Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 接入 AIDA 当月销量，更新库存缺口公式与飞书 Base 字段，并支持仅跳过运营私聊的 `BASE_ONLY` 模式。

**Architecture:** 新建独立 `AidaSalesClient` 负责按 ASIN 查询并严格解析当月销量；主流程将销量映射传给库存评估，再同步新增字段至 Base。通知层把 `BASE_ONLY` 作为保留配置值，仅抑制运营私聊。

**Tech Stack:** Python 3.11、httpx、pytest、飞书 Base API

## Global Constraints

- 公式固定为 `max(0, 当月计划 + 下月计划 - 可支撑库存 - 当月销量)`。
- 销量只取唯一响应的 `data.list[0].saleNum.saleNum`，任何接口或数据异常均使任务失败。
- token 仅来自 `AIDA_SALES_TOKEN`，以 Bearer header 发送且不得进入日志。
- `FEISHU_NOTIFICATION_TEST_OPERATOR=BASE_ONLY` 只跳过运营私聊，保留群汇总与失败通知。

---

### Task 1: AIDA 销量客户端与配置

**Files:** Create `app/aida_sales_client.py`, `tests/test_aida_sales_client.py`; Modify `app/config.py`, `tests/test_config.py`, `.env.example`

- [ ] 先写失败测试，覆盖环境变量、请求日期/筛选参数、Bearer header、`saleNum.saleNum` 解析及所有非法响应。
- [ ] 运行相关测试确认按预期失败。
- [ ] 实现最小客户端与配置读取，并保证敏感 token 不出现在异常或日志中。
- [ ] 运行相关测试确认通过。

### Task 2: 库存评估与主流程接线

**Files:** Modify `app/models.py`, `app/alert_engine.py`, `app/main.py`, `tests/test_alert_engine.py`, `tests/test_main.py`

- [ ] 先写失败测试，覆盖新公式、零下限、每个规范化 ASIN 的销量查询和查询失败传播。
- [ ] 运行相关测试确认按预期失败。
- [ ] 为 `InventoryEvaluation` 增加 `current_month_sales`，将销量客户端注入主流程并应用新公式。
- [ ] 运行相关测试确认通过。

### Task 3: Base 字段、顺序与同步值

**Files:** Modify `app/feishu_base.py`, `app/inventory_sync.py`, `tests/test_feishu_base.py`, `tests/test_inventory_sync.py`

- [ ] 先写失败测试，锁定 16 个字段的目标顺序、“当月销量”数值字段、既有 Base 补字段及记录载荷。
- [ ] 运行相关测试确认按预期失败。
- [ ] 更新字段规范和同步映射，继续保留三项人工处理字段。
- [ ] 运行相关测试确认通过。

### Task 4: `BASE_ONLY` 通知模式

**Files:** Modify `app/notification_delivery.py`, `app/main.py`, `tests/test_notification_delivery.py`, `tests/test_main.py`

- [ ] 先写失败测试，证明该模式不创建运营私聊投递，但仍发送群汇总，失败路径仍通知。
- [ ] 运行相关测试确认按预期失败。
- [ ] 实现保留值判断且不改变现有单人测试模式。
- [ ] 运行相关测试确认通过。

### Task 5: 文档与完整验证

**Files:** Modify `README.md`

- [ ] 更新公式、16 字段说明、新环境变量和 `BASE_ONLY` 使用方式。
- [ ] 运行 `pytest -q`，确认完整测试套件零失败。
- [ ] 运行 `git diff --check` 并逐项核对设计文档要求。
