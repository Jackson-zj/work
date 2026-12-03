# 赛盒 Listing 请求兼容修复设计

## 问题

`GetAmazonBaseInformationList` 对当前请求返回 HTTP 400。参数校验响应明确指出
`Input.OnSelfStartTime`、`Input.OnSelfEndTime`、`Input.UpdateStartTime` 和
`Input.UpdateEndTime` 必填。赛盒文档请求示例还包含 `status` 字段。

## 设计

保持现有按 ASIN 分批、分页查询逻辑不变，只让 Listing 请求体与赛盒文档模型一致：
在 `input` 中加入 `status: 0`，并将四个时间过滤字段设为空字符串。空字符串表示不按
上架时间或更新时间筛选，保留查询全部匹配 Listing 的现有业务语义。

不改变鉴权、重试、库存解析或飞书通知逻辑。自动化测试必须断言六个兼容字段随每次
Listing 请求发送。验证包括单元测试全集，以及一次不发送飞书消息的真实 Listing 查询。
真实查询只报告状态和记录数量，不打印凭据、Token、商品明细或完整上游响应。

