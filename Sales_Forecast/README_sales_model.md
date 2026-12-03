# 销量预测模型

## 训练

在项目目录运行：

```powershell
.venv-sales/Scripts/python train_sales_model.py
```

默认读取 `data/training_cleaned.csv`，输出至 `outputs/lightgbm_sales/`。默认搜索 40 个候选，搜索时间预算 2700 秒，单次训练最多 2500 棵树、早停 100 轮，8 线程。默认基线、独立测试和全量重训不计入搜索预算，已开始的试验允许完成。

`--trials` 指同一输出目录中期望累计完成的试验数，`--timeout` 是每次调用的搜索预算。相同输入及配置可复用搜索数据库；改变输入、时间划分或树数上限应指定新的 `--output` 目录。恢复搜索时采样器会重新设置随机种子，因此中断后候选序列不保证与连续执行完全一致。最终模型的参数、轮数和输入哈希均保存，可以复现训练。

默认使用 regression、regression_l1、Tweedie 三种目标函数，搜索叶子数、深度、学习率、每叶最少样本、行列采样和正则参数。若搜索结果不优于默认基线，则保留默认基线。调参仅使用 2025-06、2025-08 起点，训练标签截止当前起点，调参标签最晚到 2026-02。独立测试从 2026-02 起预测未来六个月，其标签不参与调参、早停或树数选择。

## 预测

```powershell
.venv-sales/Scripts/python predict_sales.py --input data/待预测.csv --output outputs/predictions.csv
```

输入须包含以下 16 个字段，无需标签，可另外保留 asin、sku 等追溯字段：

类目、站点、目标月、预测距离、产品年龄、近一月销量、前两月销量、前三月销量、前四月销量、前五月销量、前六月销量、近三月平均销量、近六月平均销量、币种、当前价格、当前月库存。

每一行表示某产品在一个当前月份月底，对未来一个目标月份的预测；预测距离为 1～6，目标月为目标月份的 1～12 月份数。历史销量、价格和库存应使用该月底已经可知的数据。数值缺失可留空；未知类别按缺失处理。输出保留输入字段，并追加“预测月销量”，非负且保留小数。

### 预测距离1～3统一模型

用同一模型训练未来1～3个月，并拒绝距离4～6：

```powershell
.venv-sales/Scripts/python train_sales_model.py --max-horizon 3 --output outputs/lightgbm_sales_unified_1_3
.venv-sales/Scripts/python predict_sales.py --model-dir outputs/lightgbm_sales_unified_1_3 --input data/待预测.csv --output outputs/unified_predictions.csv
```

### 两阶段实验模型

两阶段模型先预测目标月是否有销量，再预测有销量时的销量，最终取两者乘积。训练和推理命令：

```powershell
.venv-sales/Scripts/python train_two_stage_sales.py
.venv-sales/Scripts/python predict_sales.py --model-dir outputs/lightgbm_sales_two_stage_1_3_v2 --input data/待预测.csv --output outputs/two_stage_predictions.csv
```

此模型仅接受预测距离1～3。最新版两个阶段独立选参和树数，正式产物在 `outputs/lightgbm_sales_two_stage_1_3_v2/`。2026-02起点的历史对比中，两阶段WAPE为50.17%，原统一模型为44.78%；距离3仍差于原模型。它是实验结果，**没有替换默认模型**。逐距离、历史销量区间、概率校准和逐条预测见该目录。

按预测距离拆分的模型使用：

```powershell
.venv-sales/Scripts/python train_sales_model_by_horizon.py
.venv-sales/Scripts/python predict_sales.py --model-dir outputs/lightgbm_sales_horizon_1_3 --input data/待预测.csv --output outputs/grouped_predictions.csv
```

该目录包含预测距离1～2和距离3两个模型，仅训练及交付未来1～3个月预测。预测入口读取根目录路由信息，根据每行“预测距离”自动选择模型，并恢复原始输入顺序；距离4～6会明确报错。重新训练时，新模型先写入版本目录并完成保存加载核验，随后原子切换根路由；`run_status.json` 标记当前训练运行状态，训练中断不会破坏上一套已发布模型。

### XGBoost 1～3个月模型及对比

XGBoost 模型沿用统一 LightGBM 模型的特征、时间切分和独立测试集：

```powershell
.venv-sales/Scripts/python -m pip install xgboost
.venv-sales/Scripts/python train_xgboost_sales_model.py
.venv-sales/Scripts/python predict_sales.py --model-dir outputs/xgboost_sales_unified_1_3 --input data/待预测.csv --output outputs/xgboost_predictions.csv
```

正式结果位于 `outputs/xgboost_sales_unified_1_3/`。`comparison.json` 和
`report.md` 给出与 `outputs/lightgbm_sales_unified_1_3/` 在相同 8,412 条独立
测试记录上的对比，`comparison_predictions.csv` 保存逐条对齐预测。

### 高动销专家模型

高动销专家由统一基础模型、高销量加权专家和软门控分类器组成。门控只使用
预测时可知的历史特征，训练及预测命令为：

```powershell
.venv-sales/Scripts/python train_high_velocity_expert.py
.venv-sales/Scripts/python predict_sales.py --model-dir outputs/high_velocity_expert_1_3_20260928 --input data/待预测.csv --output outputs/high_velocity_predictions.csv
```

训练脚本用四个滚动起点选择混合参数，并要求高销量指标在多数折改善且总体
WAPE 恶化不超过 0.5 个百分点。2026-05 仅作为已复用对照，不作为新盲测。
该模型需要原 16 个字段及 10 个历史派生字段；准确字段顺序见模型目录中的
`metadata.json`。历史字段由 `historical_features.py` 按预测起点生成，不能使用
目标月份之后的数据。

### LightGBM 与 XGBoost 融合模型

融合模型以高动销 LightGBM 专家为主组件，在滚动验证稳定受益的分组中加入
XGBoost。权重按预测距离和高销量概率查表；没有稳定收益的分组自动使用零
XGBoost 权重。

```powershell
.venv-sales/Scripts/python train_tree_ensemble.py --output outputs/lightgbm_xgboost_ensemble_1_3_20260928_v2
.venv-sales/Scripts/python predict_sales.py --model-dir outputs/lightgbm_xgboost_ensemble_1_3_20260928_v2 --input data/待预测.csv --output outputs/ensemble_predictions.csv
```

正式滚动验证使用 2025-06、2025-08、2025-11 和 2026-02 四个选择折，
2026-05 只作复用历史对照。当前发布权重仅在“预测距离 2 且高销量概率高”
分组使用 20% XGBoost，其余分组保持 LightGBM 预测。完整权重及指标见模型
目录中的 `report.md`、`evaluation.json` 和 `verification.json`。

## 结果文件

- `report.md`：中文评估报告、参数、复现命令和限制。
- `model.txt` + `metadata.json`：全量训练模型及必须配套使用的特征/类别映射。
- `evaluation_model.txt` + `evaluation_metadata.json`：独立测试所用模型及类别映射。
- `best_params.json`、`search_trials.csv`、`search.sqlite3`：参数选择及搜索记录。
- `test_predictions.csv`、`test_group_metrics.csv`、`evaluation.json`：逐条预测、分组指标和总体指标。
- `data_report.json`、`run_manifest.json`、`verification.json`：数据统计、运行配置及模型加载核验。
- `requirements-lock.txt`：实际使用的依赖版本。新环境可用 `python -m pip install -r outputs/lightgbm_sales/requirements-lock.txt` 安装。

WAPE 是绝对误差和除以实际销量和，越低越好；它不是准确率。该指标按预测任务行计算，同一商品目标月份会出现在多个预测距离中，不应直接汇总为业务销量。测试指标属于测试前训练的评估模型，最终交付模型使用全量数据训练。

`outputs/lightgbm_sales_smoke/` 仅用于流程测试，`outputs/lightgbm_sales_aborted_overlap/` 是修正时间划分之前已中止的运行，均不作为最终结果。

## 检查

```powershell
.venv-sales/Scripts/python -m unittest discover -v
```

原始 CSV 保持不变。训练完成前不会生成本次运行的完成核验文件；可查看 `outputs/lightgbm_training.log` 了解当前搜索进度。
