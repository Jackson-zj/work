# 库存与采购成本

Windows 定时任务 `Inventory_Cost_Daily_0910` 每日北京时间 09:10 调用 `run-daily.ps1`，依次执行 `run.py`、`sync_base.py`、`child_detail.py`；任一步失败即停止，日志保存在项目根目录 `logs`。任务使用当前 Windows 用户的登录会话（锁屏可运行，注销后不可运行），错过计划时间后在可用时补跑，并禁止重复并发执行。需保持电脑开机、用户已登录且网络可用。

读取 `data` 下唯一的 `amazon_base_info*.csv`，仅提供产品范围和 `ProcurePrice` 采购单价。按用户要求先排除静态 `AvailableInventory` 与 `On-Way` 都为0的目录（基本已下架），缩小实时查询范围；静态库存不用于成本计算。筛选后按ASIN批量查询赛盒 `GetAmazonBaseInformationList`，获取完整分页，优先按店铺ID+ASIN+成品SKU匹配并按ListingID去重。

可用库存取实时 `AvailableInventory`，FBA采购中取实时 `Purchasing`，运输途中取实时 `Delivering`；在途数量=Purchasing+Delivering，两个拆分字段均写入。最终按月份+国家+ASIN+SKU合并店铺与站点库存：FR、ES、IT、NL并入DE，其余输出US、UK，未知国家报错。实时可用与在途都为0的汇总行跳过；Listing未完整匹配则数量留空并标记，不用静态库存补齐。同组采购单价冲突时报错，不平均取价。金额四舍五入到两位。目标为原Base内的“库存成本-国家汇总”表，不展示店铺；旧店铺成本表只保留历史，不再写入。

组合映射按表头（组合自定义SKU、子自定义SKU、SkuNum）识别唯一 CSV，当前使用 `所有组合SKU导出2026年11月17日-43401.csv`；存在多个映射文件时明确报错。旧财务 Excel 不再参与计算。启动脚本逐行实时显示标准输出和异常栈，并持续追加到根目录 `logs/inventory-cost.log`，通过步骤开始和执行结果的时间戳区分批次。每个文件上限为 10 MB，写入下一行将超限时轮换：当前文件改名为 `inventory-cost.1.log`，上一份改名为 `inventory-cost.2.log`，删除最早的一份；最多保留当前文件及两份历史文件。单行本身超过 10 MB 时保留完整行，允许该文件临时超限。

运行（在本项目目录）：

```powershell
python -m unittest discover -s tests -v
python run.py
python sync_base.py
python child_detail.py
```

`python run.py --cached` 使用上次成功查询的本地快照重新计算；快照必须标记 `inventory_source=live_listing_v1`、`catalog_filter=static_double_zero`，并包含本批Listing及分国家海外仓数据；旧静态库存结果不能用于缓存重算，映射文件改名后需重新查询。`sync_base.py` 自动定位或创建“库存成本-国家汇总”，按「统计时间 + 国家 + ASIN + 自定义SKU」更新或创建，不删除历史记录；同月已退出本批有效源的行会将库存及成本清零并标记，避免海外仓换归属后重复计数。过去月份保留。读回同时核对当月有效主键集合及清零行；失败后可重跑。需要 Python 的 httpx、python-dotenv，以及已安装并配置 bot 认证的 lark-cli。成本表和子配件明细同步均使用 bot 身份，bot 需具有目标 Base 的相应读写权限，不依赖个人 user 登录。两张表应顺序同步，沿用 run-daily.ps1 的串行流程。

凭证沿用 `D:/workspace/Local_Warehouse_Inventory_Summary/.env`，缺失时使用 `D:/workspace/Inventory Alert/.env` 或环境变量。本地仓库配置沿用前者 `config.json`。凭证不复制到本项目。国家从源店铺名称识别，合并后不展示店铺；旧 shop-aliases.json 不再用于本轮计算。

本地仓未发库存：先将已查询到库存记录的子配件 GoodNum 跨指定仓库汇总，再按每套用量取可组合整数数量的最小值。采购数量：用各子配件 GoodNum + ProcessingNum 的跨仓汇总量按相同规则组合，再减去本地仓未发库存。本地仓未发库存成本与采购成本分别用对应数量乘 ProcurePrice，四舍五入到两位小数。本地仓单仓负库存调整按跨仓净额计入并标记，净汇总仍为负时报错。未查询到记录的子配件不参与判断，并标注；有记录但数量为0的子配件仍参与取最小值。所有子配件均无记录时，未发库存、采购数量及对应成本留空。非组合产品的未发库存取自身 GoodNum，采购数量取自身 ProcessingNum。没有组合自定义SKU的映射行跳过。共享配件不在组合之间分摊，同SKU跨店铺的数量不能累加为公司总量。

统计时间使用本次运行北京时间的 YYYY-MM。源 CSV 为静态目录、单价及预筛依据，程序不会自动刷新该文件。Listing、本地仓、海外仓数量全部来自运行时接口查询，库存查询时间表示此次查询完成时间。

Listing查询固定同时覆盖在线 `status: 0` 与下架 `status: 1`，分别读取完整分页，合并后按ListingID去重。静态双零预筛后约2445个ASIN，每种状态约13批，共约26批（每批可能有多个分页）。国家汇总包含两种状态的库存。缓存还必须包含 `listing_statuses: [0,1]`，不接受仅在线的旧快照。

欧洲跨站共享库存：国家汇总前，先按“月份+欧洲店铺主体+ASIN+SKU”对DE/FR/ES/IT/NL去重。店铺主体移除独立国家段，保留Shenfu、Ruiqing等运营标识；`europe-shop-aliases.json` 显式将基西欧洲/荷兰/西班牙统一。同店铺的可用库存、采购中、运输途中各取最大值，在途重算为采购中+运输途中；不同店铺再求和到DE。US、UK不做此去重。分字段来源、原始站点及取值保存在 `work/europe-dedup-audit.json`；快照 `europe_dedup_policy` 同时校验算法版本与别名文件SHA256，旧口径缓存不可重算。存在未匹配站点时保持未知并标记；同组单价冲突报错。本次仍使用AvailableInventory字段，未切换为CurrentInventory。

海外仓分国家查询：US为3758、1005、3560；DE为963；UK为3567。按成品 ClientSKU 直接汇总 GoodNum，不使用子配件。每个国家+SKU仅分配一次：归属该组中实时可用库存+实时在途数量最多的ASIN，并列按ASIN升序选择并标记；其他ASIN的海外仓数量及成本为0，显示归属ASIN及说明。有记录为零、或完整查询无成品记录时，数量和成本均正常记0，不添加无记录异常（无其他问题时数据状态为正常）。占用成本=分配数量×ProcurePrice。候选ASIN的Listing不完整时，有正海外仓库存则暂缓该国家SKU的归属，数量和成本留空并报告；不能依据不完整数量选赢家。无有效源ASIN接收的正库存保存到未分配审计。

国家合并时，本地仓及采购数量按SKU计算一次，不累加店铺明细中的重复数量；本地仓同SKU跨国家或ASIN仍是重复展示，不能直接加总为公司总量。海外仓唯一分配不影响本地仓或子配件明细。

审计结果位于 `work`：`results.json` 为最终国家汇总，`issues.json` 为提示数据，`summary.json` 为查询范围和数量；`listings.json` 为实时Listing原始记录，`listing-match-audit.json` 为匹配及未匹配目录；`overseas-inventory.json` 按国家保存独立接口快照；`overseas-allocation.json` 保存归属、并列、暂缓及未分配正库存；`country-verification.json` 为独立实时库存、五类成本与海外仓分配守恒核验；`country-table.json` 为目标表ID，`write-receipts.json` 为写入回执，`base-verification.json` 为全量读回核验。可运行 `python work/verify_country.py` 重算独立核验。

`python child_detail.py` 将本次成本计算实际涉及的组合子配件，按子自定义SKU去重写入同Base的「子配件采购中明细」。使用 `work` 内同一批库存快照，展示 GoodNum 的跨仓汇总（当前库存）、ProcessingNum 的跨仓汇总、各仓采购中明细、关联组合与每套用量；不重新查询实时库存。明细与校验结果保存为 `work/child-details.json`、`work/子配件采购中明细.csv`、`work/child-verification.json`。重新查询并更新成本后，可运行此命令更新子配件明细。
