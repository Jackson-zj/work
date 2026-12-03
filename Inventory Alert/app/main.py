from __future__ import annotations

import hashlib
import json
import logging
from logging.handlers import RotatingFileHandler
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app.aida_sales_client import AidaSalesClient
from app.alert_engine import evaluate_inventory, next_month
from app.config import Settings
from app.feishu_base import FeishuBaseClient
from app.feishu_directory import FeishuDirectoryClient
from app.inventory_sync import plan_inventory_sync
from app.kingsoft_reader import KingsoftWorkbookReader
from app.models import DataIssue, ProductKey
from app.notification_delivery import (
    BatchNotificationError,
    build_notification_plan,
    execute_notification_plan,
)
from app.notifier import FeishuNotifier
from app.pending_alerts import count_pending_by_operator, count_unassigned
from app.saihe_client import SaiheClient
from app.sales_plan_freshness import require_fresh_sales_plan
from app.state_store import AlertEvent, StateStore


LOGGER = logging.getLogger("inventory_alert")
DEFAULT_LOG_PATH = Path("logs/inventory_alert.log")


def configure_logging(
    log_path: Path = DEFAULT_LOG_PATH,
) -> RotatingFileHandler:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    handler = RotatingFileHandler(
        log_path,
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    handler.setFormatter(formatter)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    return handler


@dataclass(frozen=True, slots=True)
class RunSummary:
    succeeded: bool
    plans_read: int = 0
    evaluations: int = 0
    issues: int = 0
    notifications_sent: int = 0
    error: str = ""


def _run_legacy(
    settings: Settings, now: datetime, reader=None, saihe=None, notifier=None,
    store=None, base_client=None, directory_client=None, aida_sales=None,
) -> RunSummary:
    reader = reader or KingsoftWorkbookReader()
    saihe = saihe or SaiheClient(settings)
    notifier = notifier or FeishuNotifier(settings)
    store = store or StateStore(settings.state_db_path)
    base_client = base_client or FeishuBaseClient(settings)
    directory_client = directory_client or FeishuDirectoryClient(settings)
    aida_sales = aida_sales or AidaSalesClient(settings)
    sent = 0
    run_id = store.start_run(now)
    try:
        if settings.sales_plan_source == "kdocs_browser":
            require_fresh_sales_plan(
                settings.sales_plan_sync_receipt_path,
                settings.sales_plan_file_path,
                now,
                settings.timezone,
            )
        plans, source_issues = reader.load_sales_plan(settings.sales_plan_file_path)
        listings = saihe.get_listing_stock([plan.key.asin for plan in plans])
        sales = aida_sales.get_current_month_sales(
            [plan.key.asin for plan in plans], now
        )
        local_now = now.astimezone(ZoneInfo(settings.timezone))
        current_month = f"{local_now.year:04d}-{local_now.month:02d}"
        evaluations, evaluation_issues = evaluate_inventory(
            plans,
            listings,
            current_month,
            sales,
            run_date=local_now.date(),
        )
        issues = _consolidate_issues([
            *source_issues, *getattr(saihe, "data_issues", []), *evaluation_issues
        ])

        shortages = [value for value in evaluations if value.is_shortage]
        operator_ids = directory_client.resolve_operator_ids({
            value.plan.operator for value in shortages
        })
        metadata = base_client.ensure_inventory_base(
            store.get_base_metadata(),
            current_month,
            next_month(current_month),
        )
        remote_records = base_client.list_inventory_records(metadata)
        sync_plan = plan_inventory_sync(
            shortages,
            remote_records,
            now,
            operator_ids,
        )
        base_client.apply_inventory_sync(metadata, sync_plan)
        store.save_base_metadata(metadata)

        current_shortage_keys = {value.listing.key for value in shortages}
        for value in shortages:
            store.mark_sent(
                AlertEvent("SHORTAGE", value.listing.key, value.shortage, ""), now
            )
        for key in store.active_keys("SHORTAGE") - current_shortage_keys:
            store.mark_sent(
                AlertEvent("SHORTAGE", key, Decimal("0"), "", resolved=True), now
            )

        final_records = base_client.list_inventory_records(metadata)
        pending_counts = count_pending_by_operator(final_records)
        delivery_plan = build_notification_plan(
            run_id,
            pending_counts,
            operator_ids,
            settings.feishu_notification_test_operator,
        )
        store.create_notification_deliveries(delivery_plan)
        delivery_report = execute_notification_plan(
            delivery_plan,
            notifier,
            store,
            metadata.url,
            lambda: datetime.now(tz=now.tzinfo),
        )
        sent += delivery_report.sent
        delivery_report = replace(
            delivery_report, unassigned_count=count_unassigned(final_records),
        )
        notifier.send_inventory_summary(
            len(shortages),
            metadata.url,
            delivery_report,
        )
        sent += 1
        if delivery_report.failed:
            raise BatchNotificationError(
                delivery_report.failed
            )

        current_issue_keys: set[ProductKey] = set()
        for issue in issues:
            key = issue.key or ProductKey("_TASK_", issue.code)
            current_issue_keys.add(key)
            event = AlertEvent("DATA_ISSUE", key, None, _fingerprint(issue))
            decision = store.decide(event)
            if decision.action != "SUPPRESS":
                notifier.send_issue(issue, decision.action)
                store.mark_sent(event, now)
                sent += 1

        for key in store.active_keys("DATA_ISSUE") - current_issue_keys:
            issue = DataIssue("RESOLVED", "此前的数据异常已修复", key)
            event = AlertEvent("DATA_ISSUE", key, None, "", resolved=True)
            if store.decide(event).action == "RESOLVE":
                notifier.send_issue(issue, "RESOLVE")
                store.mark_sent(event, now)
                sent += 1
        summary = RunSummary(True, len(plans), len(evaluations), len(issues), sent)
        store.finish_run(run_id, datetime.now(tz=now.tzinfo), True, {
            "plans": len(plans), "evaluations": len(evaluations),
            "issues": len(issues), "notifications": sent,
        })
        LOGGER.info("Inventory alert completed: plans=%d evaluations=%d issues=%d notifications=%d",
                    len(plans), len(evaluations), len(issues), sent)
        return summary
    except Exception as exc:
        message = f"执行阶段失败：{type(exc).__name__}: {exc}"
        LOGGER.exception("Inventory alert run failed")
        try:
            notifier.send_task_failure(message)
            sent += 1
        except Exception:
            LOGGER.exception("Failed to send task failure notification")
        store.finish_run(run_id, datetime.now(tz=now.tzinfo), False, {
            "notifications": sent, "error_type": type(exc).__name__,
        })
        return RunSummary(False, notifications_sent=sent, error=message)


def run(
    settings: Settings,
    now: datetime,
    reader=None,
    saihe=None,
    notifier=None,
    store=None,
    base_client=None,
    directory_client=None,
    aida_sales=None,
) -> RunSummary:
    injected = any(
        value is not None
        for value in (
            reader,
            saihe,
            notifier,
            store,
            base_client,
            directory_client,
            aida_sales,
        )
    )
    if not injected:
        from app.multi_department import run_multi_department

        return run_multi_department(settings, now)
    return _run_legacy(
        settings,
        now,
        reader,
        saihe,
        notifier,
        store,
        base_client,
        directory_client,
        aida_sales,
    )


def _json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict) or hasattr(value, "items"):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _fingerprint(issue: DataIssue) -> str:
    raw = json.dumps({
        "code": issue.code, "message": issue.message,
        "rows": issue.source_rows, "details": _json_safe(issue.details),
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _consolidate_issues(issues: list[DataIssue]) -> list[DataIssue]:
    grouped: dict[ProductKey, list[DataIssue]] = {}
    for issue in issues:
        key = issue.key or ProductKey("_TASK_", issue.code)
        grouped.setdefault(key, []).append(issue)
    result: list[DataIssue] = []
    for key, items in grouped.items():
        ordered = sorted(items, key=lambda item: (item.code, item.message))
        if len(ordered) == 1:
            result.append(ordered[0])
            continue
        result.append(DataIssue(
            "MULTIPLE_DATA_ISSUES",
            "；".join(f"{item.code}: {item.message}" for item in ordered),
            None if key.asin == "_TASK_" else key,
            tuple(sorted({row for item in ordered for row in item.source_rows})),
            {"issues": [{"code": item.code, "details": _json_safe(item.details)} for item in ordered]},
        ))
    return result


def cli() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    configure_logging()
    try:
        settings = Settings.from_env()
    except Exception as exc:
        LOGGER.error("Configuration failed: %s", exc)
        return 2
    summary = run(settings, datetime.now(tz=ZoneInfo(settings.timezone)))
    return 0 if summary.succeeded else 1


if __name__ == "__main__":
    raise SystemExit(cli())
