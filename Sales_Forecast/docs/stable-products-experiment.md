# 长期稳定产品实验

运行：`.venv-sales/Scripts/python stable_products_experiment.py`。

产品按 asin、自定义sku、站点识别。预测起点包含当前月的连续12个月必须每月有记录、销量非缺失且大于0。每个起点独立判断，未来月份不参与筛选。低波动子组要求12个月销量样本标准差/均值不超过0.5。

输出目录：`outputs/stable_products_experiment_20261006/`。

- `training.csv`：仅符合筛选条件的训练样本，保留原始特征。
- `eligibility.csv`：逐产品、逐起点筛选标记和历史波动系数。
- `matched_predictions.csv`：相同稳定样本上的全产品模型与专用模型预测。
- `evaluation.json`：逐折、预测距离、站点、高销量及低波动子组指标。
- `model/`：全量稳定样本重训的专用融合模型。
- `report.md`：结论与总体比较。

训练只使用目标月份严格早于回测起点的标签。四个滚动折选择融合参数，2026-05只作历史对照。全产品模型在每折重新训练，不使用已看过未来标签的交付模型做历史评估。

专用模型输入须提供26个特征，并事先按相同规则确认产品具有连续12个月正销量历史。推理入口不会自动检查完整12个月销量记录。

预测：`.venv-sales/Scripts/python predict_sales.py --model-dir outputs/stable_products_experiment_20261006/model --input 真实待预测文件.csv --output outputs/stable_products_predictions.csv`。

是否适合使用以报告中的推荐判定为准：同一批稳定测试行总体WAPE改善且至少3/4选择折改善。不同产品集合的WAPE不能作为专用训练收益的直接依据。
