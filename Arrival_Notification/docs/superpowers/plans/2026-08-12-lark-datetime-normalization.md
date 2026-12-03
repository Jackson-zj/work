# 飞书时间统一比较 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 统一飞书时间为上海本地无时区秒精度，消除时间格式造成的假更新。

**Architecture:** 在飞书读取边界集中规范化时间，业务模型与对账层保持现有接口。写入格式和赛盒解析不变。

**Tech Stack:** Python 3.11、`zoneinfo`、pytest。

## Global Constraints

- 有时区时间转换至 `Asia/Shanghai`，无时区时间按上海本地时间理解。
- 统一为无时区、秒精度时间。
- 建单、修改、处理时间使用同一规则。
- 不改变飞书写入格式及其他对账字段。

---

### Task 1: 规范化飞书时间

**Files:**
- Modify: `src/arrival_notification/lark_cli.py`
- Test: `tests/test_feishu.py`

**Interfaces:**
- Produces: `LarkCli._local_datetime(value: str) -> datetime`。

- [ ] 写入失败测试，证明无时区、`+08:00` 和 UTC 等价时间均解析为相同本地无时区时间，并由 `list_records()` 应用于三个时间字段。
- [ ] 运行定向测试，确认旧解析保留时区而失败。
- [ ] 使用 `ZoneInfo("Asia/Shanghai")` 实现统一解析，并替换 `list_records()` 的内联解析。
- [ ] 运行飞书测试及全量测试，确认等价时间不再触发更新、真实时间变化仍触发更新。
- [ ] 检查差异并提交。
