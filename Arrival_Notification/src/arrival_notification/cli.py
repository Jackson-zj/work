from __future__ import annotations

import argparse
import logging
import shutil
import sys
import time
from logging.handlers import RotatingFileHandler
from datetime import datetime
from pathlib import Path

from .app import evaluate_pending_orders
from .config import AppConfig
from .db import Repository
from .importer import read_initial_order_codes
from .lark_cli import LarkCli
from .notifications import build_group_card, notify_operators, send_group_summary
from .reconcile import deduplicate_records, plan_base_changes, reconcile_completed
from .saihe import SaiheClient
from .sync import sync_complete_days


def configure_logging(project_dir: Path) -> logging.Logger:
    log_path = (project_dir / "runtime" / "arrival-notification.log").resolve()
    logger = logging.getLogger("arrival_notification")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    owned = [handler for handler in logger.handlers
             if getattr(handler, "_arrival_notification_handler", False)]
    if owned and getattr(logger, "_arrival_notification_log_path", None) == str(log_path):
        return logger
    for handler in owned:
        logger.removeHandler(handler)
        handler.close()
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(formatter)
    console._arrival_notification_handler = True
    logger.addHandler(console)
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(formatter)
        file_handler._arrival_notification_handler = True
        logger.addHandler(file_handler)
    except OSError as exc:
        logger.warning("文件日志不可用 error=%s", type(exc).__name__)
    logger._arrival_notification_log_path = str(log_path)
    return logger


def execute(project_dir: Path, initialize_only=False, logger: logging.Logger | None = None) -> int:
    logger = logger or configure_logging(project_dir)
    command = "init" if initialize_only else "run"
    started = time.perf_counter()
    stage = "load_config"
    try:
        cfg = AppConfig.load(project_dir, initialization=initialize_only)
        logger.info("执行开始 command=%s notification_mode=%s", command, cfg.notification.mode)
        stage = "initialize_runtime"
        runtime = project_dir / "runtime"; runtime.mkdir(exist_ok=True)
        repo = Repository(runtime / "arrival_notification.sqlite3"); repo.initialize()
        stage = "import_excel"
        source = project_dir / "data" / "赛盒订单号去重汇总.xlsx"
        if source.exists():
            initial_codes = read_initial_order_codes(source)
            repo.upsert_pending_orders(initial_codes, datetime.now(cfg.runtime.timezone))
            logger.info("Excel 初始订单读取完成 count=%d", len(initial_codes))
        else:
            logger.info("Excel 初始订单不存在，跳过导入")
        stage = "prepare_lark_base"
        cli_path = shutil.which("lark-cli.cmd") or shutil.which("lark-cli") or "lark-cli.cmd"
        lark = LarkCli(cli_path); resource = lark.ensure_base(repo, cfg.feishu.owner_open_id)
        lark.ensure_composable_quantity_field(resource)
        logger.info("飞书多维表格资源准备完成")
        if initialize_only:
            logger.info("执行成功 command=init elapsed=%.2fs", time.perf_counter() - started)
            return 0
        saihe = SaiheClient(cfg.saihe)
        stage = "sync_orders"
        discovered = sync_complete_days(repo, saihe, datetime.now(cfg.runtime.timezone).date(),
                                        cfg.runtime.timezone, cfg.runtime.initial_sync_date,
                                        set(cfg.operator_open_ids))
        logger.info("历史订单同步完成 discovered=%d", discovered)
        stage = "read_lark_records"
        table_records = lark.list_records(resource)
        logger.info("飞书记录读取 total=%d", len(table_records))
        dedup = deduplicate_records(table_records)
        existing = dedup.existing
        logger.info("重复订单 duplicate_orders=%d duplicate_records=%d",
                    dedup.duplicate_order_codes, len(dedup.duplicates))
        completed = reconcile_completed(repo, existing, datetime.now(cfg.runtime.timezone))
        logger.info("已处理订单回写完成 completed=%d", len(completed))
        stage = "evaluate_inventory"
        pending_codes = repo.pending_order_codes()
        logger.info("待检查订单 count=%d", len(pending_codes))
        ready = evaluate_pending_orders(pending_codes, saihe, set(cfg.operator_open_ids))
        logger.info("可组合订单 ready=%d", len(ready))
        stage = "apply_lark_changes"
        changes = plan_base_changes(ready, existing, dedup.duplicates)
        for row in changes.update:
            logger.info(
                "表格记录待更新 order_code=%s fields=%s",
                row.order_code,
                ",".join(changes.update_fields[row.order_code]),
            )
        logger.info("表格变更计划 create=%d update=%d delete=%d",
                    len(changes.create), len(changes.update), len(changes.delete))
        lark.apply_changes(resource, changes, cfg.operator_open_ids)
        logger.info("表格变更应用完成")
        stage = "notify_operators"
        records = lark.list_records(resource)
        stats = notify_operators(records, cfg.operator_open_ids, resource.base_url, lark, cfg.notification)
        logger.info("提醒统计 total=%d operators=%d attempted=%d succeeded=%d failed=%d",
                    stats.total_reminders, stats.operators_due, stats.attempted, stats.succeeded, stats.failed)
        stage = "send_group_summary"
        send_group_summary(cfg.feishu.webhook_url, build_group_card(stats, resource.base_url))
        logger.info("群汇总发送完成")
        logger.info("执行成功 command=run elapsed=%.2fs", time.perf_counter() - started)
        return 0
    except Exception:
        logger.exception("执行失败 stage=%s elapsed=%.2fs", stage, time.perf_counter() - started)
        raise


def initialize_operators(project_dir: Path, logger: logging.Logger | None = None) -> int:
    logger = logger or configure_logging(project_dir)
    started = time.perf_counter()
    cfg = AppConfig.load(project_dir)
    runtime = project_dir / "runtime"
    runtime.mkdir(exist_ok=True)
    repo = Repository(runtime / "arrival_notification.sqlite3")
    repo.initialize()
    saihe = SaiheClient(cfg.saihe)
    allowed_operators = set(cfg.operator_open_ids)

    operators: dict[str, str] = {}
    excluded_codes: list[str] = []
    pending_codes = repo.pending_order_codes()
    for code in pending_codes:
        order = saihe.get_order(code)
        if order.operator in allowed_operators:
            operators[code] = order.operator
        else:
            excluded_codes.append(code)

    updated, deleted = repo.initialize_pending_operators(operators, excluded_codes)
    logger.info(
        "运营人员初始化完成 pending=%d updated=%d deleted=%d elapsed=%.2fs",
        len(pending_codes), updated, deleted, time.perf_counter() - started,
    )
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="arrival-notification")
    parser.add_argument("command", choices=["init", "run", "init-operators"])
    parser.add_argument("--project-dir", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    project_dir = args.project_dir.resolve()
    logger = configure_logging(project_dir)
    try:
        if args.command == "init-operators":
            return initialize_operators(project_dir, logger)
        return execute(project_dir, args.command == "init", logger)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr); return 1


if __name__ == "__main__": raise SystemExit(main())
