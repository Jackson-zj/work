from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
import logging
from zoneinfo import ZoneInfo

from app.aida_sales_client import AidaSalesClient
from app.alert_engine import evaluate_inventory, next_month
from app.feishu_base import DATASET_TABLE_NAMES, FeishuBaseClient
from app.feishu_directory import FeishuDirectoryClient
from app.inventory_sync import plan_inventory_sync
from app.jijia_sales_client import JijiaSalesClient
from app.kingsoft_reader import (
    DEPARTMENT1_SHEETS,
    KingsoftWorkbookReader,
    SalesPlanSource,
    merge_source_plans,
)
from app.main import RunSummary, _consolidate_issues, _fingerprint
from app.models import DataIssue, ProductKey
from app.notification_delivery import (
    BatchNotificationError,
    build_notification_plan,
    execute_notification_plan,
)
from app.notifier import FeishuNotifier
from app.pending_alerts import count_pending_by_operator, count_unassigned
from app.saihe_client import SaiheClient
from app.saihe_inventory_client import SaiheInventoryClient
from app.sales_plan_freshness import require_fresh_sales_plan
from app.sku_aggregation import group_mapped_plans, load_sku_mapping
from app.state_store import AlertEvent, BaseMetadata, StateStore
from app.tail_takeover import load_tail_takeover_asins


LOGGER = logging.getLogger("inventory_alert.multi_department")


DATASETS = (
    ("department2_us", "US", ("总表",), "目标", "二部"),
    *(
        (dataset_id, country, sheet_names, "预估单量-终版", f"一部{country}")
        for dataset_id, country, sheet_names in DEPARTMENT1_SHEETS
    ),
)


def _active_query_plans(
    plans: list, current_month: str
) -> list:
    months = (
        current_month,
        next_month(current_month),
        next_month(next_month(current_month)),
    )
    return [
        plan for plan in plans
        if not plan.aggregate_member_asins
        or sum(
            (plan.monthly_targets.get(month, Decimal("0")) for month in months),
            Decimal("0"),
        ) > 0
    ]


class _Department1Notifier:
    def __init__(self, notifier, counts):
        self.notifier = notifier
        self.counts = counts

    def send_pending_inventory(
        self, open_id: str, _total: int, url: str
    ) -> str:
        de_count, uk_count = self.counts[open_id]
        return self.notifier.send_department1_pending(
            open_id, de_count, uk_count, url
        )


class _TailTakeoverNotifier:
    def __init__(self, notifier, counts):
        self.notifier = notifier
        self.counts = counts

    def send_pending_inventory(
        self, open_id: str, _total: int, url: str
    ) -> str:
        department2_count, de_count, uk_count = self.counts
        return self.notifier.send_tail_takeover_pending(
            open_id,
            department2_count,
            de_count,
            uk_count,
            url,
        )


def run_multi_department(
    settings,
    now: datetime,
    *,
    reader=None,
    saihe=None,
    overseas=None,
    aida=None,
    jijia=None,
    notifier=None,
    store=None,
    base_client=None,
    directory_client=None,
) -> RunSummary:
    reader = reader or KingsoftWorkbookReader()
    saihe = saihe or SaiheClient(settings)
    overseas = overseas or SaiheInventoryClient(settings)
    aida = aida or AidaSalesClient(settings)
    jijia = jijia or JijiaSalesClient(settings)
    notifier = notifier or FeishuNotifier(settings)
    store = store or StateStore(settings.state_db_path)
    base_client = base_client or FeishuBaseClient(settings)
    directory_client = (
        directory_client or FeishuDirectoryClient(settings)
    )
    run_id = store.start_run(now)
    sent = 0
    base_synced = False
    try:
        if settings.sales_plan_source == "kdocs_browser":
            require_fresh_sales_plan(
                settings.sales_plan_sync_receipt_path,
                settings.sales_plan_file_path,
                now,
                settings.timezone,
            )
            require_fresh_sales_plan(
                settings.department1_sales_plan_sync_receipt_path,
                settings.department1_sales_plan_file_path,
                now,
                settings.timezone,
            )
        local_now = now.astimezone(
            ZoneInfo(settings.timezone)
        )
        year = local_now.year
        current_month = f"{year:04d}-{local_now.month:02d}"
        following_month = next_month(current_month)
        plans_by_dataset = {}
        skipped_asins_by_dataset = {}
        source_issues = []
        sku_mapping = load_sku_mapping(
            settings.sku_mapping_file_path
        )
        for (
            dataset_id,
            country,
            sheet_names,
            target_group,
            _suffix,
        ) in DATASETS:
            path = (
                settings.sales_plan_file_path
                if dataset_id == "department2_us"
                else settings.department1_sales_plan_file_path
            )
            source_year = (
                settings.sales_plan_start_year if dataset_id == "department2_us"
                else settings.department1_sales_plan_start_year
            )
            plans, issues = [], []
            for sheet_name in sheet_names:
                sheet_plans, sheet_issues = reader.load_source(
                    path,
                    SalesPlanSource(
                        dataset_id, country, sheet_name, target_group, source_year,
                        months=(
                            tuple(range(7, 13))
                            if dataset_id == "department2_us" and source_year == 2026
                            else tuple(range(1, 13))
                        ),
                        required_months=(current_month, following_month, next_month(following_month)),
                    ),
                )
                plans.extend(sheet_plans)
                issues.extend(sheet_issues)
            if len(sheet_names) > 1:
                plans, merge_issues = merge_source_plans(plans)
                issues.extend(merge_issues)
                conflicting_asins = {
                    issue.key.asin for issue in issues
                    if issue.code == "PLAN_CONFLICT" and issue.key is not None
                }
                plans = [
                    plan for plan in plans
                    if plan.key.asin not in conflicting_asins
                ]
            plans, mapping_issues = group_mapped_plans(
                plans, sku_mapping
            )
            skipped_plans = [plan for plan in plans if not plan.operator.strip()]
            skipped_asins_by_dataset[dataset_id] = {
                asin.strip().upper()
                for plan in skipped_plans
                for asin in (plan.key.asin, *plan.aggregate_member_asins)
            }
            if skipped_plans:
                LOGGER.warning(
                    "Skipping plans with blank operator dataset=%s count=%d asins=%s",
                    dataset_id, len(skipped_plans),
                    ",".join(sorted(skipped_asins_by_dataset[dataset_id])),
                )
            plans = [plan for plan in plans if plan.operator.strip()]
            plans_by_dataset[dataset_id] = plans
            source_issues.extend(issues)
            source_issues.extend(mapping_issues)

        plans_by_dataset = {
            dataset_id: _active_query_plans(plans, current_month)
            for dataset_id, plans in plans_by_dataset.items()
        }

        all_plans = [
            plan
            for plans in plans_by_dataset.values()
            for plan in plans
        ]
        listings = saihe.get_listing_stock(
            [
                asin
                for plan in all_plans
                for asin in (
                    plan.aggregate_member_asins
                    or (plan.key.asin,)
                )
            ]
        )

        preliminary = {}
        evaluation_issues = []
        for dataset_id, plans in plans_by_dataset.items():
            values, preliminary_issues = evaluate_inventory(
                plans,
                listings,
                current_month,
                run_date=local_now.date(),
            )
            preliminary[dataset_id] = values
            evaluation_issues.extend(preliminary_issues)
        active_plans_by_dataset = {
            dataset_id: [value.plan for value in values]
            for dataset_id, values in preliminary.items()
        }
        overseas_by_dataset = {}
        for dataset_id, country, *_rest in DATASETS:
            client_skus = {
                sku
                for value in preliminary[dataset_id]
                for sku in value.inventory_client_skus
            }
            overseas_by_dataset[dataset_id] = (
                overseas.get_inventory(client_skus, country)
            )

        department2_plans = active_plans_by_dataset[
            "department2_us"
        ]
        department1_plans = [
            *active_plans_by_dataset["department1_de"],
            *active_plans_by_dataset["department1_uk"],
        ]
        department2_sales = aida.get_current_month_sales(
            [
                asin
                for plan in department2_plans
                for asin in (
                    plan.aggregate_member_asins
                    or (plan.key.asin,)
                )
            ],
            now,
        )
        department1_sales = jijia.get_current_month_sales(
            [
                asin
                for plan in department1_plans
                for asin in (
                    plan.aggregate_member_asins
                    or (plan.key.asin,)
                )
            ],
            now,
        )
        sales_by_dataset = {
            "department2_us": department2_sales,
            "department1_de": department1_sales.de,
            "department1_uk": department1_sales.uk,
        }

        evaluations_by_dataset = {}
        shortages_by_dataset = {}
        for dataset_id, plans in active_plans_by_dataset.items():
            values, issues = evaluate_inventory(
                plans,
                listings,
                current_month,
                sales_by_dataset[dataset_id],
                overseas_by_dataset[dataset_id],
                run_date=local_now.date(),
            )
            evaluations_by_dataset[dataset_id] = values
            shortages_by_dataset[dataset_id] = [
                value for value in values if value.is_shortage
            ]
            evaluation_issues.extend(issues)

        department2_names = {
            value.plan.operator.strip()
            for value in shortages_by_dataset["department2_us"]
        }
        department1_names = {
            value.plan.operator.strip()
            for dataset_id in (
                "department1_de",
                "department1_uk",
            )
            for value in shortages_by_dataset[dataset_id]
        }
        takeover_asins = load_tail_takeover_asins(
            settings.tail_takeover_file_path
        )
        department2_has_takeover = any(
            value.plan.key.asin.strip().upper() in takeover_asins
            for value in shortages_by_dataset["department2_us"]
        )
        department1_has_takeover = any(
            value.plan.key.asin.strip().upper() in takeover_asins
            for dataset_id in ("department1_de", "department1_uk")
            for value in shortages_by_dataset[dataset_id]
        )
        names_to_resolve = department2_names | department1_names
        if department2_has_takeover or department1_has_takeover:
            names_to_resolve.add("张京涛")
        operator_ids = directory_client.resolve_operator_ids(
            names_to_resolve
        )
        department2_operator_ids = {
            name: operator_ids[name]
            for name in department2_names
            if name in operator_ids
        }
        if department2_has_takeover and "张京涛" in operator_ids:
            department2_operator_ids["张京涛"] = operator_ids["张京涛"]
        department1_operator_ids = {
            name: operator_ids[name]
            for name in department1_names
            if name in operator_ids
        }
        if department1_has_takeover and "张京涛" in operator_ids:
            department1_operator_ids["张京涛"] = operator_ids["张京涛"]

        metadata_by_dataset = {}
        shared_base: BaseMetadata | None = None
        for dataset_id, _country, _sheet, _group, suffix in DATASETS:
            saved = store.get_base_metadata(dataset_id)
            if (
                dataset_id == "department2_us"
                and saved is None
            ):
                saved = store.get_base_metadata()
            if saved is None and shared_base is not None:
                saved = BaseMetadata(
                    shared_base.base_token,
                    "",
                    shared_base.url,
                )
            metadata = base_client.ensure_inventory_base(
                saved,
                current_month,
                following_month,
                DATASET_TABLE_NAMES[dataset_id],
                suffix,
            )
            metadata_by_dataset[dataset_id] = metadata
            shared_base = metadata

        final_records = {}
        for dataset_id, *_ in DATASETS:
            metadata = metadata_by_dataset[dataset_id]
            remote = base_client.list_inventory_records(
                metadata
            )
            # Exclude temporarily skipped products from reconciliation so
            # existing alerts are neither changed nor deleted.
            skipped_asins = skipped_asins_by_dataset[dataset_id]
            remote = [
                record for record in remote
                if str(record.fields.get("ASIN") or "").strip().upper()
                not in skipped_asins
            ]
            plan = plan_inventory_sync(
                shortages_by_dataset[dataset_id],
                remote,
                now,
                operator_ids,
                takeover_asins=takeover_asins,
            )
            base_client.apply_inventory_sync(metadata, plan)
            store.save_base_metadata(metadata, dataset_id)
            final_records[dataset_id] = [
                record for record in base_client.list_inventory_records(metadata)
                if str(record.fields.get("ASIN") or "").strip().upper()
                not in skipped_asins
            ]

        base_synced = True
        department2_pending = count_pending_by_operator(
            final_records["department2_us"]
        )
        takeover_open_id = operator_ids.get("张京涛")
        takeover_department2_count = (
            department2_pending.pop(takeover_open_id, 0)
            if takeover_open_id is not None
            else 0
        )
        department2_operator_ids.pop("张京涛", None)
        department2_plan = build_notification_plan(
            run_id,
            department2_pending,
            department2_operator_ids,
            settings.feishu_notification_test_operator,
            delivery_scope="department2",
        )
        store.create_notification_deliveries(department2_plan)
        department2_report = execute_notification_plan(
            department2_plan,
            notifier,
            store,
            metadata_by_dataset["department2_us"].url,
            lambda: datetime.now(tz=now.tzinfo),
        )
        sent += department2_report.sent
        department2_report = replace(
            department2_report,
            unassigned_count=count_unassigned(final_records["department2_us"]),
        )
        notifier.send_inventory_summary(
            len(shortages_by_dataset["department2_us"]),
            metadata_by_dataset["department2_us"].url,
            department2_report,
        )
        sent += 1

        de_pending = count_pending_by_operator(
            final_records["department1_de"]
        )
        uk_pending = count_pending_by_operator(
            final_records["department1_uk"]
        )
        takeover_de_count = (
            de_pending.pop(takeover_open_id, 0)
            if takeover_open_id is not None
            else 0
        )
        takeover_uk_count = (
            uk_pending.pop(takeover_open_id, 0)
            if takeover_open_id is not None
            else 0
        )
        department1_operator_ids.pop("张京涛", None)
        detailed_counts = {
            open_id: (
                de_pending.get(open_id, 0),
                uk_pending.get(open_id, 0),
            )
            for open_id in set(de_pending) | set(uk_pending)
        }
        total_pending = {
            open_id: de_count + uk_count
            for open_id, (
                de_count,
                uk_count,
            ) in detailed_counts.items()
        }
        department1_plan = build_notification_plan(
            run_id,
            total_pending,
            department1_operator_ids,
            settings.feishu_notification_test_operator,
            delivery_scope="department1",
        )
        store.create_notification_deliveries(department1_plan)
        department1_report = execute_notification_plan(
            department1_plan,
            _Department1Notifier(notifier, detailed_counts),
            store,
            metadata_by_dataset["department1_de"].url,
            lambda: datetime.now(tz=now.tzinfo),
        )
        sent += department1_report.sent
        takeover_counts = (
            takeover_department2_count,
            takeover_de_count,
            takeover_uk_count,
        )
        takeover_total = sum(takeover_counts)
        takeover_operator_ids = (
            {"张京涛": takeover_open_id}
            if takeover_open_id is not None
            else {}
        )
        takeover_pending = (
            {takeover_open_id: takeover_total}
            if takeover_open_id is not None
            else {}
        )
        takeover_plan = build_notification_plan(
            run_id,
            takeover_pending,
            takeover_operator_ids,
            settings.feishu_notification_test_operator,
            delivery_scope="tail_takeover",
        )
        store.create_notification_deliveries(takeover_plan)
        takeover_report = execute_notification_plan(
            takeover_plan,
            _TailTakeoverNotifier(notifier, takeover_counts),
            store,
            metadata_by_dataset["department2_us"].url,
            lambda: datetime.now(tz=now.tzinfo),
        )
        sent += takeover_report.sent
        department1_report = replace(
            department1_report,
            unassigned_count=(count_unassigned(final_records["department1_de"])
                              + count_unassigned(final_records["department1_uk"])),
        )
        notifier.send_department1_summary(
            len(shortages_by_dataset["department1_de"]),
            len(shortages_by_dataset["department1_uk"]),
            metadata_by_dataset["department1_de"].url,
            department1_report,
        )
        sent += 1

        failed = (
            department2_report.failed
            + department1_report.failed
            + takeover_report.failed
        )
        if failed:
            raise BatchNotificationError(failed)
        issues = _consolidate_issues([
            *source_issues,
            *getattr(saihe, "data_issues", []),
            *evaluation_issues,
        ])
        current_issue_keys: set[ProductKey] = set()
        for issue in issues:
            key = issue.key or ProductKey("_TASK_", issue.code)
            current_issue_keys.add(key)
            event = AlertEvent(
                "DATA_ISSUE", key, None, _fingerprint(issue)
            )
            decision = store.decide(event)
            if decision.action != "SUPPRESS":
                notifier.send_issue(issue, decision.action)
                store.mark_sent(event, now)
                sent += 1
        for key in (
            store.active_keys("DATA_ISSUE") - current_issue_keys
        ):
            issue = DataIssue(
                "RESOLVED",
                "此前的数据异常已修复",
                key,
            )
            event = AlertEvent(
                "DATA_ISSUE", key, None, "", resolved=True
            )
            if store.decide(event).action == "RESOLVE":
                notifier.send_issue(issue, "RESOLVE")
                store.mark_sent(event, now)
                sent += 1
        issue_count = len(issues)
        plans_read = len(all_plans)
        evaluation_count = sum(
            len(values)
            for values in evaluations_by_dataset.values()
        )
        store.finish_run(
            run_id,
            datetime.now(tz=now.tzinfo),
            True,
            {
                "plans": plans_read,
                "evaluations": evaluation_count,
                "issues": issue_count,
                "notifications": sent,
            },
        )
        return RunSummary(
            True,
            plans_read,
            evaluation_count,
            issue_count,
            sent,
        )
    except Exception as exc:
        LOGGER.exception("Multi-department inventory run failed")
        try:
            notifier.send_task_failure(
                f"执行阶段失败：{type(exc).__name__}: {exc}",
                base_synced=base_synced,
            )
            sent += 1
        except Exception:
            LOGGER.exception("Failed to send task failure")
        store.finish_run(
            run_id,
            datetime.now(tz=now.tzinfo),
            False,
            {
                "notifications": sent,
                "error_type": type(exc).__name__,
            },
        )
        return RunSummary(
            False,
            notifications_sent=sent,
            error=f"{type(exc).__name__}: {exc}",
        )
