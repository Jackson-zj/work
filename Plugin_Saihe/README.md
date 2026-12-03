# 赛盒质检仓库提示

## Edge 扩展版

下载并解压 `saihe-warehouse-extension.zip`。打开 `edge://extensions`，开启开发人员模式，点击「加载解压缩的扩展」，选择包含 `manifest.json` 的文件夹。停用此前安装的油猴版，然后刷新已登录的赛盒页面。

扩展按「采购单号」表头识别列，支持纯文本和链接。鼠标停留约 300 毫秒后，扩展使用当前赛盒会话读取采购单详情的仓库字段。用户账号需要有读取该详情的权限。扩展无需本地 Node.js 服务或开放平台密钥。

## Firefox 扩展版

在 Firefox 打开 `about:debugging`，选择「此 Firefox」→「临时载入附加组件」，直接选择 `saihe-warehouse-firefox.zip`，然后刷新赛盒质检页。ZIP 内有详细说明。该包适用于 Firefox 140 及以上版本。Firefox 重启后需要重新载入，普通 Firefox 长期安装需要 Mozilla 签名。

更新共用的页面逻辑后，运行 `python extension-firefox/build.py` 重新生成 Firefox ZIP。

## 油猴版

本地 Node.js 服务独立请求赛盒开放平台。Tampermonkey 脚本在质检管理列表页监听采购单号悬停，在旁边显示仓库名。

## 启动

1. 使用 Node.js 24。将 `config.example.json` 复制为 `config.json`。
2. 填写下表中的配置。真实凭据只写入本机的 `config.json`。
3. 在项目目录运行 `node server.mjs`，保持服务运行。首次启动会生成本机授权密钥，每次启动会生成 `saihe-warehouse.user.js`。
4. 在 Chrome 或 Edge 的 Tampermonkey 中新建脚本，把生成文件的完整内容粘贴并保存。更新页面配置后，重启服务并替换已安装脚本。
5. 打开质检页，悬停在两张仓库已知的采购单上，确认仓库正确。再验证翻页、快速切换和网络错误。

| 配置项 | 填写方式 |
| --- | --- |
| `pageUrl` | 实际质检管理列表页 URL。保留用于区分页面的查询参数或 hash，去掉分页和筛选参数。如果列表在 iframe 中，填列表所在 frame 的 URL。 |
| `purchaseSelector` | 采购单号元素的 CSS 选择器，元素文本应为完整采购单号。示例中的选择器仅用于说明。 |
| `singleNoSelector` | 可选。当前表格行内显示 `Single_NO` 的元素选择器。留空时展示采购单匹配到的所有去重仓库。 |
| `customerId`、`clientId`、`clientSecret` | 从本机受控渠道填写赛盒认证配置。 |
| `tokenPath` | `GetToken` 响应中 Token 的字段路径。示例暂按 `data.token`。 |
| `authHeader`、`authPrefix` | 质检查询请求的鉴权头和前缀。示例暂按 `Authorization: Bearer …`。如果接口使用自定义头且直接填写 Token，前缀设为空字符串。 |
| `startTime`、`endTime` | 质检查询的日期范围。示例来自接口截图，实际使用时设置为覆盖当前要查的记录。 |

按截图结构解析 `data.CheckListDetailList`。分页暂按响应的 `data.nextToken` 处理，首次实际联调时需核对分页字段及 Token 失效时的响应。服务仅监听 `127.0.0.1`，生成的脚本包含本机授权密钥。每台使用电脑运行自己的服务并安装本机生成的脚本。

## 验证

运行 `node --test`。测试使用模拟赛盒接口，覆盖 Token 复用、HTTP 401 续期、分页去重、本地鉴权和生成脚本的语法。
