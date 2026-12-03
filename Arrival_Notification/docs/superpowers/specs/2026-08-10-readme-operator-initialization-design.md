# README 运营人员初始化说明设计

## 目标

补充项目安装和 `init-operators` 使用说明，避免未安装项目时 PowerShell 无法识别 `arrival-notification` 命令。

## 内容

- 在初始化步骤中加入 `python -m pip install -e .`。
- 新增一次性运营人员初始化说明，给出安装后的命令入口用法。
- 同时给出设置 `PYTHONPATH` 后通过 Python 模块运行的免安装用法。
- 说明命令会回填现有未完成订单的 `operator`，删除配置外人员的未完成订单；后续由日常增量同步维护。

## 验证

- README 中的命令与 CLI 当前支持的 `init-operators` 参数一致。
- 使用模块方式执行 `--help`，确认命令可被识别。
