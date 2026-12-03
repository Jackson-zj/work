# h=1/2/3 流量与转化率训练 Implementation Plan

> **For agentic workers:** 使用 superpowers:executing-plans 在本会话连续实施；用户已要求简写计划且无需再次确认。

**Goal:** 产出可复现的多距离数据集、模型、回测和最终三个月预测。
**Architecture:** 原点特征表与未来标签分开；每距离直接训练流量率、件数率和销量率模型，验证期选择，测试期冻结。
**Tech Stack:** Python、pandas、numpy、scikit-learn、pyarrow、unittest。
**Spec:** ../specs/2026-11-16-trained-traffic-cvr-design.md

## Global Constraints

- 原表只读；不随机切分，训练标签不得晚于原点。
- 预测距离 1/2/3；测试分别 6/5/4 折；验证原点 2025-09—12。
- 标签缺失不等于零；销量评估不能按目标流量有效性筛选。
- 无 Git 仓库，当前目录内实施并保留运行与决策记录。

## Review Focus

日历缺月、远期训练标签穿越、站点先验包含未来、未知标签覆盖、模型重载和计划覆盖的组件一致性。

## Tasks

- [x] 1. `forecast/data.py`：源文件哈希/缓存、清洗与质量；测试无效键、重复、缺失与零。
- [x] 2. `forecast/features.py`：原点特征与分距离样本；测试缺月、目标年同期、未来扰动不改变过去、训练截止。
- [x] 3. `forecast/model.py`、`forecast/evaluate.py`：带 exposure 权重的三个模型和统一指标；测试 CVR>1、零标签、共同样本、序列化。
- [x] 4. `forecast/run.py`：冻结选择、扩窗测试、全历史训练与导出；执行完整实验，核对覆盖和原点。
- [x] 5. 独立审阅、修复重要问题、完整测试、交付结果报告及复现命令。

每项先写并运行行为测试，再实现并验证；完整实验是训练验收。详细运行参数和结果写入输出目录，不把临时探索结果当成最终表现。
