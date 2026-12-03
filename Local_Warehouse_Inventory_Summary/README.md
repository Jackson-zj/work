# 子配件库存与组合 SKU 关系同步

从赛盒固定仓库拉取全部产品库存，再读取 `data/所有组合SKU导出.csv` 查找每个子配件对应的组合 SKU，并同步到飞书多维表格。库存接口是主数据源：没有组合关系的产品也会保留，视为单独一套（组合自定义 SKU 等于子自定义 SKU，每套用量为 1）；一个子配件对应多个组合时，每个“子自定义 SKU + 组合自定义 SKU”关系占一行。

记录按组合自定义 SKU 前缀进入 `TY`、`COS-CL`、`AT-ART`、`LT-WD`、`PD-PT`、`其他`六张表，并可在各表中按“组合自定义SKU”分组查看子配件。程序直接以“子自定义 SKU + 组合自定义 SKU”作为联合主键，不使用额外同步键字段。

首次使用请运行以下命令，将凭证写入被 `.gitignore` 排除的本地 `.env` 文件：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\configure-credentials.ps1
```

手动同步：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\run-sync.ps1
```

执行日志追加写入 `logs/inventory-sync.log`，时间统一使用北京时间（`Asia/Shanghai`）。日志达到 10 MB 时自动滚动，最多保留 `inventory-sync.log.1` 至 `inventory-sync.log.5` 五个历史文件。

飞书表格：https://ji5ozigr0b7.feishu.cn/base/CsGEbDsIIaJ20HsgTZKclxkinfk
