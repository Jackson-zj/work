# 新品滚动预测

按历史自然上新节奏预测未来上线款数，无需人为销售目标。研发款优先使用源表统一编号，SKU回退，跨站去重。月龄0—2为新品，3起成熟，缺日期单列。

## 首次运行

在项目根目录使用现有Python环境：
1. python -m new_product_forecast.prepare_data：只读源工作簿，生成缓存和映射审计。
2. python -m new_product_forecast.pipeline --output forecast/新品滚动预测/全新版本目录

本次交付数据：forecast/新品滚动预测/2026-11-17_v4。
Excel：outputs/new_product_forecast_20261117/2027新品研发上新与销售预测.xlsx。
默认上架截止2026-09，可靠销售截止2026-08，9月覆盖不足。补回15条缺类目源行、14个产品键。

## 每月滚动

更新产品和实际的全量CSV快照，保留已有历史和稳定研发款编号，再运行下面的命令。以下月份仅为参数示例，不表示当前已有这些实际数据。

python -m new_product_forecast.pipeline --output forecast/新品滚动预测/2027-03-更新版 --products 更新产品映射.csv --monthly 更新实际月表.csv --launch-through 2027-02 --sales-through 2027-02 --year 2027 --run-date 2027-03-17 --previous forecast/新品滚动预测/2026-11-17_v4

产品CSV：asin、自定义sku、站点、上架日期、类目、币种、统一编号（可空）、开发日期（可空）。实际CSV：asin、自定义sku、站点、年月、销量、销售额，可附销量缺失来源行数。不完整记录不进入曲线。缺失保留空值，不能用0补齐。月份完整性需由数据提供方核实。

有重跑的存量模型时加 --existing-forecast 新版预测.csv（商品键、目标年月、预测月销量）。未提供时保留原预测形状，用近三个月实际校准；原模型未覆盖产品只使用上架后观测，无观测留空。已发生且非空的实际按指标替换，缺失仍保留预测并标明。实际已上新身份替代旧虚拟批次，年度贡献报告继续保留其实际和未来贡献。

每次用全新输出目录。重复版本报错，不覆盖旧版；previous生成同月预测和上新款数差异。Excel是模型结果快照，不自行训练或定时刷新。

## 验证

python -m pytest -q：全项目回归。
python -m new_product_forecast.rolling_smoke：在outputs独立临时目录用合成实际验证0替换、三个月后成熟、旧虚拟批次消除、实际上新数保留和版本不可覆盖，不改变交付数据。

## 使用限制

留出上新数量WAPE约32%，前三月新品金额WAPE按站点约36%—60%。长月龄尚无独立全年验证。缺首次上架日期的研发款不参与上新节奏，未按缺失比例外推。当前源表快照存在存活和事后回填偏差，适合先季度小批次规划、后每月更新，不能当固定研发配额。币种分别统计，DE沿用旧模型欧洲归并。

本次不推算立项数量，缺立项取消和延期台账。开发启动时间来自历史开发至首次上架中位天数，少于10款不估算。未限制产能、预算、补货和新品对老品的替代。

## 训练新品模型

从项目根目录运行 `.venv-sales\Scripts\python.exe -m new_product_forecast.train --output outputs/新版本目录`。
使用可靠历史销量和销售额分别训练单款模型，然后乘以跨类目训练的上新款数模型结果。
可通过 `--products`、`--monthly`、`--launch-through`、`--sales-through` 和 `--year` 更新滚动输入。只做推理时加 `--model 上一版目录/model.joblib`。每次使用新输出目录。

- `count_training.csv`、`sales_training.csv` 记录按起点构造的特征和标签。`audit.json` 记录数据截止和缺失。
- `backtest_summary.csv` 和分月龄、预测距离、类目的明细比较现行公式、Ridge、LightGBM 和移除近期特征后的 LightGBM。销售评估覆盖完整实际批次和确认零上新的批次。部分缺失的批次只用于可用单款标签训练。`oracle_WAPE` 使用实际款数，便于分析款数误差的影响。
- `launch_plan.csv`、`batch_sales.csv`、`monthly_sales.csv` 和 `annual_sales.csv` 是新模型的未来批次预测。每次刷新后只保留截至月以后的虚拟批次。存量、已经上架批次及其实际数据继续由现有滚动流程提供。

最终留出的起点之后有三个月可靠销售实际。更长预测距离来自较早起点的诊断，预测结果只覆盖未来批次，年度汇总按币种分别提供。当前快照可能存在历史站点或类目信息回填。


## 单独训练三个月新品预测

`.venv-sales\Scripts\python.exe -m new_product_forecast.train_short --output outputs/三个月预测新版本`

默认起点为 2026-09，销售特征截至 2026-08。可用 `--products`、`--monthly`、`--launch-through`、`--sales-through` 更新快照。每个起点只预测未来三个自然月。

- `count_training.csv`、`sales_training.csv` 提供款数、单款销售及批次总销售标签。确认零上新时批次贡献为零。缺失销量或金额标签按指标留空。
- `backtest_summary.csv`、`backtest_by_horizon.csv`、`backtest_monthly_summary.csv` 记录配对回测。月度误差先汇总所有候选均有预测且实际已知的批次。早期验证的月度 WAPE 用于选型，最后三个月单独留出。
- `monthly_launches.csv`、`batch_sales_by_currency.csv`、`monthly_sales.csv` 分别给出每月预计款数、批次逐月贡献及月度销售汇总。预计款数保留小数，金额按本币给出。两阶段候选使用与其销售模型配套的款数候选。

两条新品训练命令每次完成后都会在输出版本目录生成 `model_report.md`。报告包含训练数据、回测指标和现行公式对比。需要与历史训练版本比较时，使用 `--previous-report <历史输出目录>`，可用 `--previous-method <历史方法>` 指定对照方法，默认是 `tree`。历史比较使用实际值一致的配对明细。已有输出可用 `python -m new_product_forecast.report <输出目录> --previous <历史输出目录>` 补生成报告。
