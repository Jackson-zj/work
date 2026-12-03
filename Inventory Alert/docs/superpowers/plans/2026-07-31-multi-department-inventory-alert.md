# 多部门多站点库存预警实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在现有库存预警任务中加入运营一部 DE/UK、海外库存、积加销量及三张独立飞书预警表，并保持二部原有通知行为。

**Architecture:** 使用统一处理管线和三个数据集配置。计划、Listing、销量和海外库存先规范化，再按数据集独立计算与同步；二部和一部分别生成通知与审计。

**Tech Stack:** Python 3.13、openpyxl、httpx、SQLite、pytest、飞书 Base v3 API。

## Global Constraints

- 二部读取“总表/目标”，一部读取“总DE、总UK/预估单量-终版”。
- Listing 国家固定为二部 US、一部 DE、一部 UK。
- 海外仓 ID 固定为 `963,1005,3560,3567`。
- 可支撑库存必须包含海外库存。
- 二部销量继续使用 AIDA；一部销量使用积加。
- 积加签名为紧凑 JSON Body 拼接 App Key 后计算小写 MD5。
- 积加业务请求之间至少间隔 5 秒。
- 自动测试不得请求真实外部服务或暴露任何凭据。

---

### Task 1：配置、数据模型与计划表读取

**Files:** `app/config.py`、`app/models.py`、`app/kingsoft_reader.py`、`.env.example`、对应测试。

- [ ] 增加一部文件、赛盒海外仓和积加配置。
- [ ] 为计划记录增加数据集/国家信息，为库存评估增加海外库存。
- [ ] 将工作簿读取器改为数据集配置驱动。
- [ ] 用测试确认二部只读“目标”，DE/UK 只读“预估单量-终版”。

### Task 2：按国家过滤和合并 Listing

**Files:** `app/alert_engine.py`、`app/saihe_client.py`、对应测试。

- [ ] 在合并前按 US、DE、UK 过滤 Listing。
- [ ] 同国家多 Listing 汇总库存桶和去重后的 `clientSKU`。
- [ ] 覆盖无匹配、国家无法解析及不同数据集同 ASIN 的测试。

### Task 3：赛盒海外库存客户端

**Files:** 新建 `app/saihe_inventory_client.py`，修改 `app/models.py`、对应测试。

- [ ] 按 `clientSKU` 批量调用 `GetBatchProductInventory`。
- [ ] 实现分页校验、`goodNum` 汇总和安全错误处理。
- [ ] 将 SKU 海外库存映射回三个数据集的 ASIN。

### Task 4：积加一部销量客户端

**Files:** 新建 `app/jijia_sales_client.py`，修改 `app/config.py`、对应测试。

- [ ] 实现 Token 获取、紧凑 JSON Body 和 MD5 签名。
- [ ] 实现每批 20 ASIN、每页 100 条及 5 秒全局限流。
- [ ] 按国家将 UK 归 UK、US 忽略、其余归 DE。
- [ ] 覆盖鉴权刷新、分页、非法响应和敏感信息保护测试。

### Task 5：库存计算与飞书字段

**Files:** `app/alert_engine.py`、`app/inventory_sync.py`、`app/feishu_base.py`、`app/notifier.py`、对应测试。

- [ ] 将海外库存加入可支撑库存与预计缺口。
- [ ] 在“采购中”之后增加“海外库存”字段。
- [ ] 更新飞书记录投影、消息展示和字段顺序测试。

### Task 6：三张 Base 表和状态迁移

**Files:** `app/feishu_base.py`、`app/state_store.py`、对应测试。

- [ ] 将旧“库存预警”安全迁移为“库存预警-二部”。
- [ ] 创建并校验一部 DE/UK 表及各自工作流。
- [ ] 按数据集保存表、字段、工作流和预警状态元数据。
- [ ] 保证三个表的增量同步互不影响。

### Task 7：二部/一部独立通知

**Files:** `app/notification_delivery.py`、`app/notifier.py`、`app/state_store.py`、对应测试。

- [ ] 保持二部原个人卡片和群汇总行为。
- [ ] 一部个人卡片及群卡片分别展示 DE、UK 和合计。
- [ ] 为通知审计增加二部/一部 audience，允许同一人在两个范围各有记录。

### Task 8：主流程集成与文档

**Files:** `app/main.py`、`README.md`、主流程测试。

- [ ] 串联三份计划、赛盒 Listing、海外库存、AIDA、积加和三表同步。
- [ ] 在飞书写入前完成全部外部读取、计算、人员解析和结构校验。
- [ ] 更新运行说明、配置说明、失败语义和通知说明。

### Task 9：完整验证

- [ ] 运行全部 pytest，修复所有回归。
- [ ] 执行静态语法检查和 `git diff --check`。
- [ ] 使用真实工作簿做只读解析对账。
- [ ] 经用户授权后执行真实接口只读试运行，不写飞书。
- [ ] 检查最终 diff 与设计逐项对应，不包含凭据或临时文件。

