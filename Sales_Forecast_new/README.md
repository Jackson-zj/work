# Sales Forecast：流量与件数转化率

按月末原点，直接预测未来 1、2、3 个月的 Sessions 与件数转化率，再相乘得到销售件数。每个距离独立训练，保留直接销量模型及稳定延续/同比等对照。

最新实验：欧洲大陆 DE/FR/ES/IT/NL 合并为 DE，按 ASIN＋SKU＋合并站点聚合，并改用固定流量规则。入口：

```console
python -m forecast.eu_experiment
```

结果在 `outputs/eu_fixed_flow_h123_20261116/report.md`，三个月预测为该目录 `forecast_h123.csv`，训练数据的 CSV 与 Parquet 位于其 `datasets/`。该实验会分别比较流量规则、转化率规则/模型与同粒度模型对照，不能直接将不同聚合粒度的总体 WAPE 相减当作方法收益。

```console
python -m unittest discover -s tests -v
python -m forecast.run --output outputs/traffic_cvr_h123_20261116
```

源文件为 `data/*.xlsx`，跳过 Excel 锁文件，原表只读。首次读取六份 Excel，之后按文件 SHA-256 验证缓存。运行会输出训练日志；若需要保存日志，可重定向到 `outputs/training_h123.log`。

## 数据与切分

- 清洗/原点特征/三个距离样本位于 `outputs/datasets`。样本中 `origin` 为已知数据月份，`target` 为目标月份；`y_*` 为标签，绝不进入预测特征；`label_available=False` 不能当销量零。
- 原始 154,281 行，其中有效 ASIN 151,864 行；2024-01—04 流量缺失。无效键和异常详情在 `quality.json`。
- 验证原点 2025-09—12，最后标签 2026-03 到达；冻结规则后测试原点 2026-04—09。现有标签支持 h=1/2/3 分别 6/5/4 折。
- 每个原点只用截至原点已到达的训练标签；预测池为原点存在的店铺 × ASIN。测试输出缺失实际、原点未知新品的覆盖情况。
- 特征 schema 分 core、extended（历史价格/广告）、no_sales（移除个体销量/订单/转化历史）。初轮固定浅树参数，验证只选特征组及稳定基线融合，不用测试调参。

## 查看结果

运行完成后先查看 `outputs/traffic_cvr_h123_20261116/conclusion.md`，完整细节在 `report.md`、`test_metrics.csv`、`coverage.csv`、`component_diagnostics.json`。总体 WAPE、逐月 WAPE 和站点/SKU 汇总层误差分别输出，不能混用。`test_stability.csv` 按原点近3月的流量和转化率变异系数分组，查看稳定商品是否更容易预测。

`forecast_h123.csv` 的 `predicted_sessions × predicted_unit_cvr = forecast_units` 为验证选定的分量方案；`split_pure` 是两项均用训练模型的结果；`direct_selected` 是新训练直接销量对照；`selected_overall` 是验证期在所有候选中选出的方案。方法选择和融合系数在验证期冻结，不依据测试分数反向选择。

最终预测原点为 2026-10，三个目标月为 2026-11、2026-12、2027-01。即使当前时间已到 11 月中旬，也不使用尚未提供的 11 月实际。

SKU 汇总依赖源表原始映射，尚未校验组合装采购换算，不直接用于生成采购单。源表无库存，模型预测已实现销售，不能推断断货损失。广告归因/退款等事后报表字段可能回填，扩展特征效果不等于严格实时快照效果。

## 广告组计划覆盖

计划 CSV 使用 `shop,asin,origin,horizon,planned_sessions,planned_unit_cvr,plan_reason`，每行至少提供一项计划分量。转化率填写小数（如 0.06），件数率允许超过 1；零有效，负数拒绝。商品键必须已存在于预测文件，禁止重复键和无理由覆盖。

```console
python -m forecast.plan --input outputs/traffic_cvr_h123_20261116/forecast_h123.csv --plans my_plans.csv --output outputs/forecast_with_plans.csv
```

保留原模型值、计划值、原因与 UTC 应用时间，只重算计划后的乘积，不修改模型训练结果。没有历史计划快照，这个模式不能用历史实际冒充计划回测。

## 复现与模型

`run_manifest.json` 保存源 SHA-256、环境、固定参数；`selection.json` 保存验证选择；`training_audit.json` 保存每次训练的标签截止与行数。清洗缓存同时校验清洗函数/数值字段映射/pandas版本；折缓存按源哈希和数据/特征/模型代码哈希隔离，删除本运行目录的 `fold_cache` 可从头训练。

本次训练后修正了流量诊断遗漏零流量的问题，并补充稳定性分组；预测、销量评分和验证选择没有改变。`training_source_snapshot` 保留当次训练源码，`postprocessing_revision.json` 记录后处理修订，`verification.json` 保存独立复算检查。

模型按 `models/h1`、`h2`、`h3` 保存，可通过 `forecast.model.ForecastModel.load(path).predict(samples)` 重用；输入特征表必须由相同版本流程生成。仅加载本项目可信 joblib 文件。
