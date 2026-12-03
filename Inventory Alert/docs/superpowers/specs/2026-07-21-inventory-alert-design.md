# 库存预警小模块设计

日期：2026-07-21  
状态：设计已确认

## 1. 目标与范围

构建一个独立运行的 Python 定时任务，以金山在线计划表为业务主表，读取 Amazon 商品 2026 年 8月至12月的目标销量，调用赛盒 Amazon Listing API 获取库存信息。当库存不足以覆盖当前月与下月计划销量时，通过飞书群机器人通知运营。

第一版只处理 Amazon 商品，不建设管理后台，不纳入整体 AI 运营架构。程序每天北京时间 09:00 运行一次，并保存告警状态以避免重复通知。

## 2. 核心业务规则

每个商品的计算口径为：

```text
可支撑库存 = availableInventory + delivering + purchasing
计划需求 = 当前月目标销量 + 下月目标销量
库存缺口 = 计划需求 - 可支撑库存
```

`库存缺口 > 0` 时触发库存不足预警；库存缺口小于或等于 0 时库存充足。

若缺少当前月或下月计划、计划值无效，程序不得将缺失值按 0 处理。该商品跳过库存判断，并触发计划数据异常。因计划表当前只覆盖 2026 年 8月至12月，2026 年 12月运行时缺少 2027 年 1月计划会按数据异常处理。

## 3. 数据源

### 3.1 金山计划表

计划表为业务主表，主要字段为：

| 字段 | 用途 |
|---|---|
| 自定义SKU | 对应赛盒 `clientSKU` |
| ASIN | 对应赛盒 `asin`，并用于驱动 API 查询 |
| 运营 | 飞书通知中的责任人信息 |
| 产品中文名称 | 飞书通知中的商品名称 |
| BL–BP | 2026 年 8月至12月目标销量 |

程序固定读取名为 `总表` 的工作表；若该 Sheet 不存在则任务失败，不得退回活动工作表。程序不能把 BL–BP 列号作为长期业务规则。读取表头后，应将 `2026.8` 至 `2026.12` 转换为标准月份键 `2026-08` 至 `2026-12`。

金山文档接入采用统一接口：

```python
load_sales_plan() -> list[SalesPlan]
```

优先使用金山文档开放平台 API；若暂时无法获得权限，则通过人工导出的 `.xlsx` 文件接入。两种读取方式输出相同的标准数据结构，不影响后续模块。

### 3.2 赛盒 API

基础地址：

```text
https://erpopenplatform.irobotbox.com
```

商户号：`1536`

接口：

```text
POST /api/Authorize/Auth/GetToken
POST /api/Listing/AmazonProductBase/GetAmazonBaseInformationList
```

Amazon Listing API 的请求参数使用计划表 ASIN 集合。接口每页最多 200 条；程序对 ASIN 分批查询，并对每批结果执行分页，直到数据读取完成。

使用的响应字段为：

| 字段 | 用途 |
|---|---|
| `asin` | 商品匹配 |
| `clientSKU` | 商品匹配 |
| `productNameCN` | 商品名称校验和展示 |
| `availableInventory` | 可用库存 |
| `delivering` | 运输途中 |
| `purchasing` | 采购中 |
| `orderSourceID` | 多 Listing 异常诊断 |
| `orderSourceName` | 多 Listing 异常诊断 |
| `listingID` | 多 Listing 异常诊断 |

## 4. 匹配与去重

计划表作为主表驱动任务：

1. 读取并校验计划表。
2. 提取有效 ASIN，分批调用赛盒 API。
3. 使用 `(asin, clientSKU)` 将 API 结果匹配回计划表。
4. 计划表中不存在的 Listing 不参与计算。
5. 计划表有记录但 API 无匹配结果时，报告数据异常。

计划表可能存在重复的 `(asin, clientSKU)`：

- 同组只有一条记录时正常使用。
- 同组多条记录且 2026 年 8月至12月的目标销量逐月一致时，仅保留一条。
- 任意月份目标销量不一致时，不计算该商品，并报告重复计划冲突。
- 比较前统一清理首尾空格，并将数字文本和数值转换成统一数值格式，使 `1200` 和 `"1200"` 视为相同。

当赛盒 API 对同一 `(asin, clientSKU)` 返回多条 Listing 时，第一版不自动求和，以免把不同站点或重复 Listing 错误合并。程序报告多记录异常，并在异常详情中列出 `orderSourceID`、`orderSourceName` 和 `listingID`。

## 5. 模块设计

```text
inventory-alert/
├── app/
│   ├── config.py
│   ├── kingsoft_reader.py
│   ├── saihe_client.py
│   ├── normalizer.py
│   ├── alert_engine.py
│   ├── notifier.py
│   ├── state_store.py
│   └── main.py
├── tests/
├── data/
│   └── inventory_alert.db
├── .env.example
└── requirements.txt
```

- `config.py`：加载并校验环境变量及业务配置。
- `kingsoft_reader.py`：从金山 API 或导出文件读取计划数据。
- `saihe_client.py`：获取 Token，分批及分页查询 Listing，处理一次 Token 失效重试。
- `normalizer.py`：标准化 SKU、ASIN、月份和数值。
- `alert_engine.py`：执行去重、匹配、数据校验和库存计算。
- `notifier.py`：生成并发送飞书库存、异常和任务失败消息。
- `state_store.py`：使用 SQLite 保存告警状态和运行记录。
- `main.py`：编排一次完整任务，并返回可供任务计划程序判断的退出码。

## 6. 一次运行的数据流

1. 加载配置，确定当前月和下月。
2. 读取计划表并完成字段标准化。
3. 按 `(asin, clientSKU)` 执行计划表去重和冲突检测。
4. 用有效 ASIN 分批调用 Amazon Listing API。
5. 将 API 结果按 `(asin, clientSKU)` 匹配回计划表。
6. 执行完整性校验和库存计算。
7. 根据 SQLite 中的上次状态决定是否发送飞书通知。
8. 保存新的告警状态、任务摘要和通知结果。

若计划表或赛盒 API 整体不可用，本次任务失败并发送任务失败通知。程序不得把接口失败解释为零库存。

## 7. 数据异常规则

以下情况跳过对应商品的库存判断，并产生数据异常：

- `clientSKU` 或 ASIN 为空。
- 重复计划行的 8月至12月目标销量不一致。
- 当前月或下月目标销量为空、非数字或负数。
- 赛盒 API 找不到对应 `(asin, clientSKU)`。
- 同一 `(asin, clientSKU)` 返回多条 Listing。
- API 库存字段为空、非数字或负数。

异常首次出现时通知；异常内容改变时再次通知；内容未变化时不重复通知；异常修复后发送异常解除通知。

## 8. 飞书通知规则

飞书通知第一版使用群机器人 Webhook。

库存预警发送条件：

- 首次出现库存缺口时发送。
- 缺口较上次扩大时再次发送。
- 缺口未变化，或缩小但仍不足时，不重复发送。
- 从库存不足恢复为库存充足时，发送库存预警解除。

SQLite 状态键使用：

```text
告警类型 + asin + clientSKU
```

库存不足消息应包含商品名称、ASIN、自定义 SKU、运营、当前月及下月计划、三类库存、可支撑库存和预计缺口。

任务级故障应发送单独的任务失败消息，包含失败阶段、发生时间和不含密钥的错误摘要。

## 9. 配置与安全

以下配置通过环境变量读取：

```text
SAIHE_BASE_URL
SAIHE_CUSTOMER_ID
SAIHE_CLIENT_ID
SAIHE_CLIENT_SECRET
FEISHU_WEBHOOK_URL
SALES_PLAN_SOURCE
SALES_PLAN_FILE_PATH
TIMEZONE=Asia/Shanghai
```

ClientID、ClientSecret、Token 和飞书 Webhook 不得写入代码、设计文档、日志或 Git。`.env` 必须加入 `.gitignore`，仓库只提供不含真实值的 `.env.example`。鉴于原 ClientSecret 已经通过聊天发送，实施前应在赛盒后台轮换，并只将新值保存到部署环境。

## 10. 运行与可观测性

第一版通过 Windows 任务计划程序或 Linux cron 在每天北京时间 09:00 运行。日志按天滚动，并记录：

- 任务开始和结束时间。
- 计划表有效行数、去重数和异常数。
- 查询到的 Listing 数量。
- 库存预警新增、更新、解除数量。
- 飞书消息发送成功和失败数量。

日志必须对请求头和敏感配置脱敏。程序以非零退出码表示任务失败。

## 11. 测试与验收

自动化测试至少覆盖：

- 可支撑库存刚好等于两月计划时不预警。
- 可支撑库存比两月计划少 1 时预警。
- 三类库存正确相加。
- 重复计划且逐月一致时只计算一次。
- 重复计划且任一月份不一致时报告异常。
- 缺少当前月或下月计划时报告异常。
- API 无匹配 Listing 时报告异常。
- ASIN 相同但 `clientSKU` 不同时不会串货。
- API 返回多条相同匹配键时报告异常。
- 相同告警不会每天重复发送。
- 缺口扩大后再次提醒。
- 库存恢复后发送解除通知。
- Token 失效时仅重新获取并重试一次；仍失败则任务失败。
- API 分批和分页查询不会遗漏数据。

第一版验收标准：连续试运行 7 天，无漏读、重复轰炸和静默失败；抽查商品的计算结果与人工计算一致。

## 12. 第一版不包含

- 管理后台或可视化看板。
- 自动创建采购单。
- 从上游填报单直接获取计划销量。
- 非 Amazon 渠道。
- 对多站点、多 Listing 库存进行未经确认的自动聚合。
