from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.config import Settings
from app.models import ListingStock, ProductKey, SalesPlan
from app.state_store import StateStore


NOW = datetime(2026, 8, 1, 1, tzinfo=UTC)
KEY = ProductKey("B0192VWSSY", "WD0000008")


class Reader:
    def __init__(self, fail=False): self.fail = fail
    def load_sales_plan(self, path):
        if self.fail: raise RuntimeError("workbook unavailable")
        return [SalesPlan(KEY, "沈涛", "48片叠叠高", {"2026-08": Decimal("100"), "2026-09": Decimal("100"), "2026-10": Decimal("100")}, (3,))], []


class Saihe:
    def get_listing_stock(self, asins):
        return [ListingStock(KEY, 1, 9, "Amazon-US", Decimal("50"), Decimal("20"), Decimal("10"))]


class AidaSales:
    def __init__(self, sales=Decimal("0"), fail=False):
        self.sales = sales
        self.fail = fail
        self.calls = []

    def get_current_month_sales(self, asins, now):
        self.calls.append((list(asins), now))
        if self.fail:
            raise RuntimeError("sales unavailable")
        return {asin: self.sales for asin in asins}


class Notifier:
    def __init__(self, fail_direct_for=None, fail_summary=False):
        self.inventory = []
        self.summaries = []
        self.pending = []
        self.issues = []
        self.task_failures = []
        self.fail_direct_for = fail_direct_for
        self.fail_summary = fail_summary
    def send_inventory(self, value, action): self.inventory.append(action)
    def send_inventory_summary(self, count, url, report):
        if self.fail_summary:
            raise RuntimeError("summary unavailable")
        self.summaries.append((count, url, report))
    def send_pending_inventory(self, open_id, count, url):
        if open_id == self.fail_direct_for:
            from app.notifier import NotificationError

            raise NotificationError(
                "direct unavailable",
                operation="send_direct_message",
                http_status=400,
                error_code="230013",
            )
        self.pending.append((open_id, count, url))
        return f"om-{open_id}"
    def send_issue(self, issue, action): self.issues.append(action)
    def send_task_failure(self, message): self.task_failures.append(message)


class BaseClient:
    def __init__(
        self, remote=(), fail_apply=False, final_remote=None,
        fail_final_read=False,
    ):
        self.remote = list(remote)
        self.final_remote = list(
            remote if final_remote is None else final_remote
        )
        self.fail_apply = fail_apply
        self.fail_final_read = fail_final_read
        self.calls = []
        self.plans = []
        self.synced = False

    def ensure_inventory_base(self, metadata, current_month, next_month):
        from app.state_store import BaseMetadata

        self.synced = False
        self.calls.append("ensure")
        return BaseMetadata(
            "base", "table", "https://example.test/base", (), (
                ("complete", "wkf1"), ("reopen", "wkf2"),
            ),
        )

    def list_inventory_records(self, metadata):
        self.calls.append("list")
        if self.synced:
            if self.fail_final_read:
                raise RuntimeError("final Base read unavailable")
            return self.final_remote
        return self.remote

    def apply_inventory_sync(self, metadata, plan):
        self.calls.append("apply")
        self.plans.append(plan)
        if self.fail_apply:
            raise RuntimeError("base unavailable")
        self.synced = True


class DirectoryClient:
    def __init__(self, result=None, error=None):
        self.result = result or {"沈涛": "ou-shentao"}
        self.error = error
        self.calls = []

    def resolve_operator_ids(self, names):
        self.calls.append(set(names))
        if self.error:
            raise self.error
        return self.result


def run_job(
    config, now, reader, saihe, notifier, store, base=None, directory=None,
    aida_sales=None,
):
    from app.main import run
    return run(
        config, now, reader, saihe, notifier, store,
        base_client=base or BaseClient(),
        directory_client=directory or DirectoryClient(),
        aida_sales=aida_sales or AidaSales(),
    )


def settings(tmp_path):
    return Settings("https://example.test", 1536, "id", "secret", "https://example.test/hook", sales_plan_file_path=tmp_path / "plan.xlsx", state_db_path=tmp_path / "state.db")


def summary_pairs(notifier):
    return [
        (count, url)
        for count, url, _ in notifier.summaries
    ]


def test_single_department_missing_operator_still_syncs_and_reports_unassigned(tmp_path):
    from app.inventory_sync import RemoteAlertRecord

    config = settings(tmp_path)
    directory = DirectoryClient()
    directory.result = {}
    notifier = Notifier()
    base = BaseClient(final_remote=[RemoteAlertRecord("unassigned", {
        "ASIN": KEY.asin, "运营": None, "处理状态": "待处理",
        "系统提示": "原运营：沈涛；负责人待分配",
    })])
    summary = run_job(config, NOW, Reader(), Saihe(), notifier,
                      StateStore(config.state_db_path), base, directory)
    assert summary.succeeded, notifier.task_failures
    assert base.plans[0].creates[0]["运营"] is None
    assert notifier.pending == []
    assert notifier.summaries[0][2].unassigned_count == 1


def test_run_queries_sales_and_applies_sales_adjusted_shortage(tmp_path):
    config = settings(tmp_path)
    sales = AidaSales(Decimal("50"))
    base = BaseClient()

    summary = run_job(
        config, NOW, Reader(), Saihe(), Notifier(),
        StateStore(config.state_db_path), base, aida_sales=sales,
    )

    assert summary.succeeded is True
    assert sales.calls == [([KEY.asin], NOW)]
    assert base.plans[0].creates[0]["预计缺口"] == 170


def test_sales_failure_stops_before_base_sync_and_sends_task_failure(tmp_path):
    config = settings(tmp_path)
    notifier = Notifier()
    base = BaseClient()

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        StateStore(config.state_db_path), base,
        aida_sales=AidaSales(fail=True),
    )

    assert summary.succeeded is False
    assert base.calls == []
    assert len(notifier.task_failures) == 1


def test_run_refreshes_same_shortage_base_every_day(tmp_path):
    config = settings(tmp_path); notifier = Notifier(); store = StateStore(config.state_db_path); base = BaseClient()
    first = run_job(config, NOW, Reader(), Saihe(), notifier, store, base)
    second = run_job(config, NOW + timedelta(days=1), Reader(), Saihe(), notifier, store, base)
    assert first.notifications_sent == 1
    assert second.notifications_sent == 1
    assert notifier.inventory == []
    assert summary_pairs(notifier) == [
        (1, "https://example.test/base")
    ] * 2
    assert base.calls == ["ensure", "list", "apply", "list"] * 2
    assert len(base.plans) == 2


def test_run_keeps_group_summary_and_sends_post_sync_pending_count(
    tmp_path,
):
    from app.inventory_sync import RemoteAlertRecord

    config = settings(tmp_path)
    notifier = Notifier()
    base = BaseClient(final_remote=[
        RemoteAlertRecord("one", {
            "ASIN": KEY.asin,
            "处理状态": "待处理",
            "运营": [{"id": "ou-shentao"}],
        }),
        RemoteAlertRecord("done", {
            "ASIN": "DONE",
            "处理状态": "已完成",
            "运营": [{"id": "ou-shentao"}],
        }),
    ])

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        StateStore(config.state_db_path), base,
    )

    assert summary.succeeded is True
    assert summary.notifications_sent == 2
    assert summary_pairs(notifier) == [
        (1, "https://example.test/base")
    ]
    assert notifier.pending == [
        ("ou-shentao", 1, "https://example.test/base")
    ]
    assert base.calls == ["ensure", "list", "apply", "list"]


def test_notification_test_operator_limits_direct_recipient(tmp_path):
    from app.inventory_sync import RemoteAlertRecord

    class DongReader(Reader):
        def load_sales_plan(self, path):
            plans, issues = super().load_sales_plan(path)
            plan = plans[0]
            return [SalesPlan(
                plan.key,
                "董婧",
                plan.product_name,
                plan.monthly_targets,
                plan.source_rows,
            )], issues

    config = replace(
        settings(tmp_path),
        feishu_notification_test_operator="董婧",
    )
    notifier = Notifier()
    base = BaseClient(final_remote=[
        RemoteAlertRecord("dong", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-dong"}],
        }),
        RemoteAlertRecord("other", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-other"}],
        }),
    ])
    directory = DirectoryClient({
        "董婧": "ou-dong",
        "其他": "ou-other",
    })

    summary = run_job(
        config, NOW, DongReader(), Saihe(), notifier,
        StateStore(config.state_db_path), base, directory,
    )

    assert summary.succeeded is True
    assert notifier.pending == [
        ("ou-dong", 1, "https://example.test/base")
    ]


def test_missing_notification_test_operator_skips_direct_messages(
    tmp_path,
):
    from app.inventory_sync import RemoteAlertRecord

    config = replace(
        settings(tmp_path),
        feishu_notification_test_operator="董婧",
    )
    notifier = Notifier()
    base = BaseClient(final_remote=[
        RemoteAlertRecord("other", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-other"}],
        }),
    ])

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        StateStore(config.state_db_path), base,
        DirectoryClient({
            "沈涛": "ou-shentao",
            "董婧": "ou-dong",
            "其他": "ou-other",
        }),
    )

    assert summary.succeeded is True
    assert summary_pairs(notifier) == [
        (1, "https://example.test/base")
    ]
    assert notifier.pending == []


def test_base_only_skips_direct_delivery_but_keeps_group_summary(tmp_path):
    from app.inventory_sync import RemoteAlertRecord

    config = replace(
        settings(tmp_path),
        feishu_notification_test_operator="BASE_ONLY",
    )
    notifier = Notifier()
    store = StateStore(config.state_db_path)
    base = BaseClient(final_remote=[
        RemoteAlertRecord("one", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-shentao"}],
        }),
    ])

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier, store, base,
    )

    assert summary.succeeded is True
    assert notifier.pending == []
    assert summary_pairs(notifier) == [
        (1, "https://example.test/base")
    ]
    assert store.get_notification_deliveries(1) == ()


def test_base_only_keeps_task_failure_notification(tmp_path):
    config = replace(
        settings(tmp_path),
        feishu_notification_test_operator="BASE_ONLY",
    )
    notifier = Notifier()

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        StateStore(config.state_db_path), BaseClient(fail_apply=True),
    )

    assert summary.succeeded is False
    assert len(notifier.task_failures) == 1


def test_source_failure_sends_task_failure(tmp_path):
    config = settings(tmp_path); notifier = Notifier()
    summary = run_job(config, NOW, Reader(fail=True), Saihe(), notifier, StateStore(config.state_db_path))
    assert summary.succeeded is False
    assert len(notifier.task_failures) == 1
    assert summary.notifications_sent == 1


def test_two_issues_for_same_product_are_one_stable_notification(tmp_path):
    from app.models import DataIssue

    class IssueReader(Reader):
        def load_sales_plan(self, path):
            plans, _ = super().load_sales_plan(path)
            return plans, [
                DataIssue("ISSUE_A", "first", KEY, (3,)),
                DataIssue("ISSUE_B", "second", KEY, (3,)),
            ]

    config = settings(tmp_path); notifier = Notifier(); store = StateStore(config.state_db_path)
    first = run_job(config, NOW, IssueReader(), Saihe(), notifier, store)
    second = run_job(config, NOW + timedelta(days=1), IssueReader(), Saihe(), notifier, store)
    assert first.notifications_sent == 2  # one shortage plus one consolidated issue
    assert second.notifications_sent == 1
    assert notifier.issues == ["OPEN"]


def test_empty_plan_after_blank_asins_finishes_without_failure(tmp_path):

    class EmptyReader:
        def load_sales_plan(self, path): return [], []

    config = settings(tmp_path); notifier = Notifier()
    base = BaseClient()
    summary = run_job(config, NOW, EmptyReader(), Saihe(), notifier, StateStore(config.state_db_path), base)
    assert summary.succeeded is True
    assert summary.plans_read == 0
    assert notifier.task_failures == []
    assert summary_pairs(notifier) == [
        (0, "https://example.test/base")
    ]
    assert base.plans[0].creates == ()


def test_shortage_state_key_uses_api_client_sku(tmp_path):

    class ApiSkuSaihe:
        def get_listing_stock(self, asins):
            return [ListingStock(
                ProductKey(KEY.asin, "API-SKU"), 1, 9, "Amazon-US",
                Decimal("50"), Decimal("20"), Decimal("10"),
            )]

    config = settings(tmp_path)
    store = StateStore(config.state_db_path)

    run_job(config, NOW, Reader(), ApiSkuSaihe(), Notifier(), store)

    assert store.active_keys("SHORTAGE") == {ProductKey(KEY.asin, "API-SKU")}


def test_missing_online_listing_is_skipped_without_data_issue(tmp_path):

    class EmptySaihe:
        def get_listing_stock(self, asins):
            return []

    config = settings(tmp_path)
    notifier = Notifier()

    summary = run_job(
        config, NOW, Reader(), EmptySaihe(), notifier,
        StateStore(config.state_db_path),
    )

    assert summary.succeeded is True
    assert summary.evaluations == 0
    assert summary.issues == 0
    assert notifier.inventory == []
    assert summary_pairs(notifier) == [
        (0, "https://example.test/base")
    ]
    assert notifier.issues == []


def test_api_sku_change_resolves_stale_shortage_key(tmp_path):

    class ChangingSkuSaihe:
        def __init__(self):
            self.calls = 0

        def get_listing_stock(self, asins):
            self.calls += 1
            sku = "API-A" if self.calls == 1 else "API-B"
            return [ListingStock(
                ProductKey(KEY.asin, sku), 1, 9, "Amazon-US",
                Decimal("50"), Decimal("20"), Decimal("10"),
            )]

    config = settings(tmp_path)
    notifier = Notifier()
    store = StateStore(config.state_db_path)
    saihe = ChangingSkuSaihe()

    run_job(config, NOW, Reader(), saihe, notifier, store)
    run_job(config, NOW + timedelta(days=1), Reader(), saihe, notifier, store)

    assert notifier.inventory == []
    assert len(notifier.summaries) == 2
    assert store.active_keys("SHORTAGE") == {ProductKey(KEY.asin, "API-B")}


def test_aggregated_api_sku_change_resolves_stale_shortage_key(tmp_path):

    class ChangingListingSetSaihe:
        def __init__(self):
            self.calls = 0

        def get_listing_stock(self, asins):
            self.calls += 1
            second_sku = "API-B" if self.calls == 1 else "API-C"
            return [
                ListingStock(ProductKey(KEY.asin, "API-A"), 1, 9, "Amazon-US",
                             Decimal("20"), Decimal("10"), Decimal("5")),
                ListingStock(ProductKey(KEY.asin, second_sku), 2, 10, "Shop US",
                             Decimal("20"), Decimal("10"), Decimal("5")),
            ]

    config = settings(tmp_path)
    notifier = Notifier()
    store = StateStore(config.state_db_path)
    saihe = ChangingListingSetSaihe()

    run_job(config, NOW, Reader(), saihe, notifier, store)
    run_job(config, NOW + timedelta(days=1), Reader(), saihe, notifier, store)

    assert notifier.inventory == []
    assert store.active_keys("SHORTAGE") == {ProductKey(KEY.asin, "API-A, API-C")}


def test_resolved_shortage_disappears_without_resolve_message(tmp_path):
    from app.inventory_sync import RemoteAlertRecord

    class RecoveringSaihe:
        def __init__(self): self.calls = 0
        def get_listing_stock(self, asins):
            self.calls += 1
            available = Decimal("50") if self.calls == 1 else Decimal("350")
            return [ListingStock(KEY, 1, 9, "Amazon-US", available, Decimal("20"), Decimal("10"))]

    config = settings(tmp_path); notifier = Notifier(); store = StateStore(config.state_db_path); base = BaseClient([RemoteAlertRecord("rec1", {"ASIN": KEY.asin})]); saihe = RecoveringSaihe()
    run_job(config, NOW, Reader(), saihe, notifier, store, base)
    run_job(config, NOW + timedelta(days=1), Reader(), saihe, notifier, store, base)

    assert base.plans[1].delete_record_ids == ("rec1",)
    assert summary_pairs(notifier)[-1] == (
        0, "https://example.test/base"
    )
    assert notifier.inventory == []
    assert store.active_keys("SHORTAGE") == set()


def test_base_failure_does_not_send_success_summary(tmp_path):
    config = settings(tmp_path); notifier = Notifier(); store = StateStore(config.state_db_path)
    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier, store,
        BaseClient(fail_apply=True),
    )

    assert summary.succeeded is False
    assert summary.notifications_sent == 1
    assert notifier.summaries == []
    assert len(notifier.task_failures) == 1
    assert store.active_keys("SHORTAGE") == set()
    assert store.get_base_metadata() is None


def test_final_base_read_failure_sends_no_success_notification(
    tmp_path,
):
    config = settings(tmp_path)
    notifier = Notifier()
    base = BaseClient(fail_final_read=True)

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        StateStore(config.state_db_path), base,
    )

    assert summary.succeeded is False
    assert notifier.summaries == []
    assert notifier.pending == []
    assert len(notifier.task_failures) == 1


def test_group_summary_failure_keeps_direct_audit_results(tmp_path):
    from app.inventory_sync import RemoteAlertRecord

    config = settings(tmp_path)
    notifier = Notifier(fail_summary=True)
    store = StateStore(config.state_db_path)
    base = BaseClient(final_remote=[
        RemoteAlertRecord("a", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-shentao"}],
        }),
    ])

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        store, base,
    )

    assert summary.succeeded is False
    assert notifier.summaries == []
    assert notifier.pending == [
        ("ou-shentao", 1, "https://example.test/base")
    ]
    assert store.get_notification_deliveries(1)[0].status == "SENT"
    assert len(notifier.task_failures) == 1


def test_direct_failure_continues_later_recipients_and_records_all_results(
    tmp_path,
):
    from app.inventory_sync import RemoteAlertRecord

    config = settings(tmp_path)
    notifier = Notifier(fail_direct_for="ou-a")
    store = StateStore(config.state_db_path)
    base = BaseClient(final_remote=[
        RemoteAlertRecord("a", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-a"}],
        }),
        RemoteAlertRecord("b", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-b"}],
        }),
    ])

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        store, base,
        DirectoryClient({
            "沈涛": "ou-shentao",
            "张三": "ou-a",
            "李四": "ou-b",
        }),
    )

    assert summary.succeeded is False
    assert notifier.pending == [
        ("ou-b", 1, "https://example.test/base")
    ]
    report = notifier.summaries[0][2]
    assert (report.attempted, report.sent, report.failed) == (2, 1, 1)
    assert len(notifier.task_failures) == 1
    rows = store.get_notification_deliveries(1)
    assert [row.status for row in rows] == ["FAILED", "SENT"]


def test_test_mode_audits_target_and_every_skipped_operator(tmp_path):
    from app.inventory_sync import RemoteAlertRecord

    config = replace(
        settings(tmp_path),
        feishu_notification_test_operator="董婧",
    )
    notifier = Notifier()
    store = StateStore(config.state_db_path)
    base = BaseClient(final_remote=[
        RemoteAlertRecord("dong", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-dong"}],
        }),
        RemoteAlertRecord("other", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-other"}],
        }),
    ])
    directory = DirectoryClient({
        "沈涛": "ou-shentao",
        "董婧": "ou-dong",
        "其他": "ou-other",
    })

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        store, base, directory,
    )

    assert summary.succeeded is True
    rows = store.get_notification_deliveries(1)
    assert [
        (row.operator_name, row.status) for row in rows
    ] == [
        ("董婧", "SENT"),
        ("其他", "SKIPPED_TEST_MODE"),
    ]
    report = notifier.summaries[0][2]
    assert (
        report.expected,
        report.attempted,
        report.sent,
        report.skipped,
    ) == (2, 1, 1, 1)


def test_audit_update_failure_stops_later_recipients(tmp_path):
    from app.inventory_sync import RemoteAlertRecord

    class FailingAuditStore(StateStore):
        def mark_notification_sent(
            self, run_id, operator_open_id, message_id, attempted_at, *, delivery_scope="legacy"
        ):
            raise RuntimeError("audit update unavailable")

    config = settings(tmp_path)
    notifier = Notifier()
    store = FailingAuditStore(config.state_db_path)
    base = BaseClient(final_remote=[
        RemoteAlertRecord("a", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-a"}],
        }),
        RemoteAlertRecord("b", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-b"}],
        }),
    ])
    directory = DirectoryClient({
        "沈涛": "ou-shentao",
        "张三": "ou-a",
        "李四": "ou-b",
    })

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        store, base, directory,
    )

    assert summary.succeeded is False
    assert [item[0] for item in notifier.pending] == ["ou-a"]
    assert [
        row.status for row in store.get_notification_deliveries(1)
    ] == ["PLANNED", "PLANNED"]
    assert notifier.summaries == []


def test_plan_insert_failure_sends_no_direct_message(tmp_path):
    from app.inventory_sync import RemoteAlertRecord

    class FailingPlanStore(StateStore):
        def __init__(self, path):
            super().__init__(path)
            self.plan_insert_attempted = False

        def create_notification_deliveries(self, deliveries):
            self.plan_insert_attempted = True
            raise RuntimeError("audit insert unavailable")

    config = settings(tmp_path)
    notifier = Notifier()
    store = FailingPlanStore(config.state_db_path)
    base = BaseClient(final_remote=[
        RemoteAlertRecord("a", {
            "处理状态": "待处理",
            "运营": [{"id": "ou-shentao"}],
        }),
    ])

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier, store, base,
    )

    assert summary.succeeded is False
    assert store.plan_insert_attempted is True
    assert notifier.pending == []
    assert notifier.summaries == []


def test_base_metadata_commits_only_after_remote_write(tmp_path):
    config = settings(tmp_path); notifier = Notifier(); store = StateStore(config.state_db_path)

    class InspectingBaseClient(BaseClient):
        def apply_inventory_sync(self, metadata, plan):
            assert store.get_base_metadata() is None
            return super().apply_inventory_sync(metadata, plan)

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier, store, InspectingBaseClient()
    )

    assert summary.succeeded is True
    metadata = store.get_base_metadata()
    assert metadata.base_token == "base"


def test_run_preserves_process_fields_across_daily_updates(tmp_path):
    from app.inventory_sync import RemoteAlertRecord

    config = settings(tmp_path)
    notifier = Notifier()
    store = StateStore(config.state_db_path)
    base = BaseClient([RemoteAlertRecord("rec1", {
        "ASIN": KEY.asin,
        "预计缺口": 10,
        "处理状态": "已完成",
        "开始预警时间": "2026-07-20 08:00:00",
        "处理完成时间": "2026-07-21 12:00:00",
    })])

    summary = run_job(config, NOW, Reader(), Saihe(), notifier, store, base)

    assert summary.succeeded is True
    fields = base.plans[0].updates[0][1]
    assert fields["预计缺口"] == 220
    assert fields["运营"] == [{"id": "ou-shentao"}]
    assert "处理状态" not in fields
    assert "开始预警时间" not in fields
    assert "处理完成时间" not in fields
    assert summary_pairs(notifier) == [
        (1, "https://example.test/base")
    ]


def test_run_deletes_resolved_asin_and_notifies_with_base_url(tmp_path):
    from app.inventory_sync import RemoteAlertRecord

    class RecoveredSaihe:
        def get_listing_stock(self, asins):
            return [ListingStock(
                KEY, 1, 9, "Amazon-US",
                Decimal("350"), Decimal("20"), Decimal("10"),
            )]

    config = settings(tmp_path)
    notifier = Notifier()
    base = BaseClient([RemoteAlertRecord("rec1", {"ASIN": KEY.asin})])

    summary = run_job(
        config, NOW, Reader(), RecoveredSaihe(), notifier,
        StateStore(config.state_db_path), base,
    )

    assert summary.succeeded is True
    assert base.plans[0].delete_record_ids == ("rec1",)
    assert summary_pairs(notifier) == [
        (0, "https://example.test/base")
    ]


def test_duplicate_remote_asin_fails_without_applying_or_success_summary(tmp_path):
    from app.inventory_sync import RemoteAlertRecord

    config = settings(tmp_path)
    notifier = Notifier()
    base = BaseClient([
        RemoteAlertRecord("one", {"ASIN": KEY.asin}),
        RemoteAlertRecord("two", {"ASIN": KEY.asin.lower()}),
    ])

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        StateStore(config.state_db_path), base,
    )

    assert summary.succeeded is False
    assert "apply" not in base.calls
    assert notifier.summaries == []
    assert len(notifier.task_failures) == 1


def test_base_failure_does_not_commit_shortage_state_or_send_success_summary(
    tmp_path,
):
    config = settings(tmp_path)
    notifier = Notifier()
    store = StateStore(config.state_db_path)
    base = BaseClient(fail_apply=True)

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier, store, base,
    )

    assert summary.succeeded is False
    assert store.active_keys("SHORTAGE") == set()
    assert notifier.summaries == []
    assert len(notifier.task_failures) == 1


def test_unresolved_operator_fails_before_any_base_call(tmp_path):
    from app.feishu_directory import OperatorResolutionError

    config = settings(tmp_path)
    notifier = Notifier()
    base = BaseClient()
    directory = DirectoryClient(
        error=OperatorResolutionError("operator not found: 沈涛")
    )

    summary = run_job(
        config, NOW, Reader(), Saihe(), notifier,
        StateStore(config.state_db_path), base, directory,
    )

    assert summary.succeeded is False
    assert directory.calls == [{"沈涛"}]
    assert base.calls == []
    assert notifier.summaries == []
    assert len(notifier.task_failures) == 1


def test_kdocs_source_requires_today_receipt_before_reader_or_external_calls(
    tmp_path,
):
    config = replace(
        settings(tmp_path),
        sales_plan_source="kdocs_browser",
        sales_plan_sync_receipt_path=tmp_path / "missing-sync.json",
    )
    reader = Reader()
    reader.called = False
    original = reader.load_sales_plan

    def tracked(path):
        reader.called = True
        return original(path)

    reader.load_sales_plan = tracked
    notifier = Notifier()
    base = BaseClient()

    summary = run_job(
        config, NOW, reader, Saihe(), notifier,
        StateStore(config.state_db_path), base,
    )

    assert summary.succeeded is False
    assert reader.called is False
    assert base.calls == []
    assert len(notifier.task_failures) == 1


def test_kdocs_source_with_valid_today_receipt_continues(tmp_path):
    from app.sales_plan_freshness import write_sync_receipt

    config = replace(
        settings(tmp_path),
        sales_plan_source="kdocs_browser",
        sales_plan_sync_receipt_path=tmp_path / "sync.json",
    )
    config.sales_plan_file_path.write_bytes(b"plan")
    write_sync_receipt(
        config.sales_plan_sync_receipt_path,
        config.sales_plan_file_path,
        NOW,
        "source",
    )

    summary = run_job(
        config, NOW, Reader(), Saihe(), Notifier(),
        StateStore(config.state_db_path),
    )

    assert summary.succeeded is True
