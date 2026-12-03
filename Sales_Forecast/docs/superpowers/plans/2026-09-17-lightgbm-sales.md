# LightGBM 简要实施计划

设计：../specs/2026-09-17-lightgbm-sales-design.md，用户已确认。

1. 新增 test_sales_model.py，验证跨年目标月份、截止日期隔离、特征排除、未知类别与零分母指标。
2. 新增 sales_model.py（数据、编码、指标、预测加载）和 train_sales_model.py（回测、Optuna、评估、保存）；新增 predict_sales.py 命令入口。
3. 在项目 .venv-sales 中安装 LightGBM、Optuna、pandas、scikit-learn。先运行单元测试及小数据端到端试运行。
4. 默认参数基线后运行 40 次、45 分钟预算的双时间起点搜索；独立测试不参与调参及早停。保存每次试验与断点数据库。
5. 独立测试、全量重训，核验加载一致性，生成中文报告及依赖版本。原 CSV 不修改。

按用户要求连续执行，无需再次确认实施计划。

完成记录：5个新增测试及全项目19个测试通过；40次搜索完成，最优Tweedie，802棵树；独立测试WAPE 51.72%；全部485,710行重训完成，1000行保存加载预测一致，原始输入哈希未改变。追加按实际目标销量分档诊断，见 outputs/lightgbm_sales/sales_band_report.md。
