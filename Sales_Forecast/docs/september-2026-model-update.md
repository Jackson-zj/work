# 2026年9月数据更新与重训

源表：`data/每月数据对比表-美国+欧洲21.9-26.9.xlsx`。

原始月份生成：

```powershell
.venv-sales/Scripts/python build_training_dataset.py --source "data/每月数据对比表-美国+欧洲21.9-26.9.xlsx" --end-month 2026-09 --output outputs/sales_training_202401_202609
.venv-sales/Scripts/python update_september_data.py
.venv-sales/Scripts/python train_tree_ensemble.py --input outputs/september_update_20261103/training.csv --output outputs/lightgbm_xgboost_ensemble_1_3_20261103
```

训练采用原来的六个月历史不全为零/空的筛选规则，保留26个预测时可知特征。月度数据已包含2026-09；监督样本的最新预测起点为2026-08。空白实际销量保持缺失。

训练集和9月误差结果：`outputs/september_update_20261103/`。

- `training.csv`：更新后的26特征训练数据。
- `manifest.json`：数据规模、清洗规则和旧月份修订数。
- `verification.json`：全部目标标签与月度销量逐条对齐验证。
- `september_alignment.csv`：全部产品键外连接结果，包括缺失与新增键。
- `september_errors.csv`：仅匹配且实际销量已知的产品误差。
- `september_evaluation.json`：总体、站点、实际销量区间指标及预测文件哈希。
- `top100_errors.csv`：绝对误差最大的100个产品。
- `report.md`：中文误差报告。

旧预测文件可能被Excel另存为GBK，脚本兼容该编码，并使用“距初始起点月数=1”定位9月，避免日期格式改变影响筛选。旧预测文件只读。9月实际值不参与旧预测的重算。

新模型目录：`outputs/lightgbm_xgboost_ensemble_1_3_20261103/`；支持未来1至3个月，输入26个特征。价格和库存须使用真实预测起点当月值。

```powershell
.venv-sales/Scripts/python predict_sales.py --model-dir outputs/lightgbm_xgboost_ensemble_1_3_20261103 --input 真实待预测文件.csv --output outputs/predictions_20261103.csv
```

9月误差只覆盖实际销量已知且可对齐的产品，不将空白当作零。原预测生成于2026-11-03，是未使用9月实际值的历史预测核对，不属于9月前部署的前瞻盲测。
