from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from openpyxl import Workbook

from app.config import Settings
from app.jijia_sales_client import JijiaSalesResult
from app.models import ListingStock, ProductKey, SalesPlan
from app.multi_department import run_multi_department
from app.state_store import BaseMetadata


NOW = datetime(2026, 7, 31, tzinfo=UTC)


@pytest.mark.parametrize("skipped_dataset", ["department2_us", "department1_de", "department1_uk"])
def test_blank_operator_is_skipped_and_existing_alert_is_preserved(tmp_path, monkeypatch, skipped_dataset):
    from app.inventory_sync import RemoteAlertRecord
    from app.feishu_base import DATASET_TABLE_NAMES

    class BlankReader(Reader):
        def load_source(self, path, source):
            plans, issues = super().load_source(path, source)
            if source.dataset_id == skipped_dataset:
                plans = [replace(plan, operator=" \t ") for plan in plans]
            return plans, issues

    skipped_asin = {"department2_us": "US-ASIN", "department1_de": "DE-ASIN", "department1_uk": "UK-ASIN"}[skipped_dataset]

    class ExistingBase(CapturingBase):
        def list_inventory_records(self, metadata):
            if metadata.table_id == DATASET_TABLE_NAMES[skipped_dataset]:
                return [RemoteAlertRecord("keep-skipped", {
                    "ASIN": skipped_asin, "运营": [{"id": "ou-old"}], "处理状态": "待处理",
                })]
            return []

    monkeypatch.setattr("app.multi_department.load_tail_takeover_asins", lambda _: frozenset())
    settings = Settings("url", 1, "id", "secret", "hook")
    base, notifier, directory, aida, jijia = ExistingBase(), Notifier(), CapturingDirectory(), Aida(), Jijia()
    result = run_multi_department(
        settings, NOW, reader=BlankReader(), saihe=ShortageSaihe(), overseas=Overseas(),
        aida=aida, jijia=jijia, notifier=notifier, store=Store(),
        base_client=base, directory_client=directory,
    )
    assert result.succeeded, notifier.failures
    assert "" not in directory.names
    skipped_plan = base.plans[["department2_us", "department1_de", "department1_uk"].index(skipped_dataset)]
    assert skipped_plan.creates == ()
    assert skipped_plan.updates == ()
    assert skipped_plan.delete_record_ids == ()
    assert skipped_asin not in (aida.asins or []) + (jijia.asins or [])


def test_missing_cross_year_column_stops_before_services_and_base(tmp_path, monkeypatch):
    from app.kingsoft_reader import KingsoftWorkbookReader

    path = tmp_path / "plan.xlsx"
    book = Workbook()
    book.active.title = "总表"
    book.active.append([None] * 4 + ["目标"])
    book.active.append(["自定义SKU", "ASIN", "运营", "产品中文名称", *range(1, 13)])
    book.save(path)
    book.close()
    settings = Settings("url", 1, "id", "secret", "hook", sales_plan_file_path=path)
    monkeypatch.setattr("app.multi_department.load_sku_mapping", lambda _: {})
    notifier, base = Notifier(), CapturingBase()
    result = run_multi_department(
        settings, datetime(2026, 11, 2, tzinfo=UTC), reader=KingsoftWorkbookReader(),
        saihe=object(), overseas=object(), aida=object(), jijia=object(),
        notifier=notifier, store=Store(), base_client=base, directory_client=object(),
    )
    assert not result.succeeded
    assert "2027-01" in notifier.failures[0]
    assert base.tables == []
    assert base.plans == []


def test_missing_operators_sync_all_tables_and_only_notify_active_users(tmp_path, monkeypatch):
    from app.inventory_sync import RemoteAlertRecord, to_jsonable
    from app.state_store import StateStore

    class MissingDirectory:
        def resolve_operator_ids(self, names):
            return {name: f"ou-{name}" for name in names if name == "department1_uk-operator"}

    class RoundtripBase(CapturingBase):
        def __init__(self):
            super().__init__()
            self.records = {}

        def list_inventory_records(self, metadata):
            return self.records.get(metadata.table_id, [])

        def apply_inventory_sync(self, metadata, plan):
            super().apply_inventory_sync(metadata, plan)
            self.records[metadata.table_id] = [
                RemoteAlertRecord(str(i), to_jsonable(fields))
                for i, fields in enumerate(plan.creates)
            ]

    class CaptureNotifier(Notifier):
        def __init__(self):
            super().__init__()
            self.direct = []
            self.reports = []

        def send_inventory_summary(self, count, url, report):
            super().send_inventory_summary(count, url, report)
            self.reports.append(report)

        def send_department1_summary(self, de_count, uk_count, url, report):
            super().send_department1_summary(de_count, uk_count, url, report)
            self.reports.append(report)

        def send_department1_pending(self, open_id, de_count, uk_count, url):
            self.direct.append((open_id, de_count, uk_count))
            return "message-active"

    settings = Settings("https://saihe.test", 1536, "id", "secret", "https://feishu.test/hook",
        sales_plan_file_path=tmp_path / "department2.xlsx",
        department1_sales_plan_file_path=tmp_path / "europe.xlsx",
        state_db_path=tmp_path / "state.db")
    monkeypatch.setattr("app.multi_department.load_tail_takeover_asins", lambda _: frozenset())
    base, notifier = RoundtripBase(), CaptureNotifier()
    result = run_multi_department(settings, NOW, reader=Reader(), saihe=ShortageSaihe(),
        overseas=Overseas(), aida=Aida(), jijia=Jijia(), notifier=notifier,
        store=StateStore(settings.state_db_path), base_client=base, directory_client=MissingDirectory())

    assert result.succeeded, notifier.failures
    assert len(base.plans) == 3
    assert notifier.direct == [("ou-department1_uk-operator", 0, 1)]
    assert [report.unassigned_count for report in notifier.reports] == [1, 1]
    assert notifier.department1[0][:2] == (1, 1)


class Reader:
    def __init__(self):
        self.sources = []

    def load_source(self, _path, source):
        self.sources.append(source)
        asin = {
            "department2_us": "US-ASIN",
            "department1_de": "DE-ASIN",
            "department1_uk": "UK-ASIN",
        }[source.dataset_id]
        result = [SalesPlan(
            ProductKey(asin, f"{asin}-SKU"),
            f"{source.dataset_id}-operator",
            asin,
            {"2026-07": Decimal("10"), "2026-08": Decimal("10"), "2026-09": Decimal("10")},
            (1,),
            source.dataset_id,
            source.country,
        )]
        if source.dataset_id == "department1_de":
            result.append(SalesPlan(
                ProductKey("OFFLINE-ASIN", "OFFLINE-SKU"),
                "offline-operator",
                "offline",
                {
                    "2026-07": Decimal("10"),
                    "2026-08": Decimal("10"),
                    "2026-09": Decimal("10"),
                },
                (2,),
                source.dataset_id,
                source.country,
            ))
        return result, []


class Saihe:
    data_issues = ()

    def get_listing_stock(self, asins):
        countries = {"US-ASIN": "US", "DE-ASIN": "DE", "UK-ASIN": "UK"}
        return [
            ListingStock(
                ProductKey(asin, f"{asin}-SKU"),
                index,
                index,
                f"Amazon-{countries[asin]}",
                Decimal("100"),
                Decimal("0"),
                Decimal("0"),
            )
            for index, asin in enumerate(asins, 1)
            if asin in countries
        ]


class Overseas:
    def __init__(self):
        self.calls = []

    def get_inventory(self, skus, country):
        self.calls.append((country, set(skus)))
        value = {"US": "1", "DE": "2", "UK": "3"}[country]
        return {sku: Decimal(value) for sku in skus}


class Aida:
    def __init__(self):
        self.asins = None

    def get_current_month_sales(self, asins, _now):
        self.asins = list(asins)
        return {asin: Decimal("0") for asin in asins}


class Jijia:
    def __init__(self):
        self.asins = None

    def get_current_month_sales(self, asins, _now):
        self.asins = list(asins)
        return JijiaSalesResult(
            {asin: Decimal("0") for asin in asins},
            {asin: Decimal("0") for asin in asins},
        )


class Store:
    def __init__(self):
        self.saved = []
        self.finished = None

    def start_run(self, _now):
        return 1

    def get_base_metadata(self, _dataset_id=None):
        return None

    def save_base_metadata(self, metadata, dataset_id=None):
        self.saved.append((dataset_id, metadata.table_id))

    def create_notification_deliveries(self, _plan):
        pass

    def active_keys(self, _alert_type):
        return set()

    def decide(self, _event):
        raise AssertionError("no issues expected")

    def mark_sent(self, _event, _now):
        raise AssertionError("no issues expected")

    def finish_run(self, _run_id, _now, succeeded, summary):
        self.finished = (succeeded, summary)


class Base:
    def __init__(self):
        self.tables = []

    def ensure_inventory_base(
        self, _saved, _current, _following, table_name, workflow_suffix
    ):
        self.tables.append((table_name, workflow_suffix))
        return BaseMetadata("base", table_name, "https://example.test/base")

    def list_inventory_records(self, _metadata):
        return []

    def apply_inventory_sync(self, _metadata, plan):
        assert not plan.creates


class Directory:
    def resolve_operator_ids(self, names):
        assert names == set()
        return {}


class ShortageSaihe(Saihe):
    def get_listing_stock(self, asins):
        return [
            replace(
                listing,
                available_inventory=Decimal("0"),
            )
            for listing in super().get_listing_stock(asins)
        ]


class CapturingBase(Base):
    def __init__(self):
        super().__init__()
        self.plans = []

    def apply_inventory_sync(self, _metadata, plan):
        self.plans.append(plan)


class CapturingDirectory:
    def __init__(self):
        self.names = None

    def resolve_operator_ids(self, names):
        self.names = set(names)
        return {name: f"ou-{name}" for name in names}


class Notifier:
    def __init__(self):
        self.department2 = []
        self.department1 = []
        self.failures = []

    def send_inventory_summary(self, count, url, report):
        self.department2.append((count, url, report.sent))

    def send_department1_summary(self, de_count, uk_count, url, report):
        self.department1.append((
            de_count,
            uk_count,
            url,
            report.expected,
            report.attempted,
            report.sent,
            report.failed,
        ))

    def send_task_failure(self, message, *, base_synced=False):
        self.failures.append(message)

    def send_issue(self, _issue, _action):
        raise AssertionError("no issues expected")


def test_browser_source_requires_both_receipts_before_reading_plans(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
):
    import app.multi_department
    from app.sales_plan_freshness import FreshnessError

    settings = Settings(
        "https://saihe.test",
        1536,
        "id",
        "secret",
        "https://feishu.test/hook",
        sales_plan_source="kdocs_browser",
        sales_plan_file_path=tmp_path / "department2.xlsx",
        sales_plan_sync_receipt_path=tmp_path / "department2-sync.json",
        department1_sales_plan_file_path=tmp_path / "department1.xlsx",
        department1_sales_plan_sync_receipt_path=(
            tmp_path / "department1-sync.json"
        ),
    )
    checks = []

    def require(receipt, plan, _now, _timezone):
        checks.append((receipt, plan))
        if len(checks) == 2:
            raise FreshnessError("department1 receipt is missing")

    monkeypatch.setattr(
        app.multi_department,
        "require_fresh_sales_plan",
        require,
    )
    reader = Reader()
    notifier = Notifier()

    result = run_multi_department(
        settings,
        NOW,
        reader=reader,
        saihe=object(),
        overseas=object(),
        aida=object(),
        jijia=object(),
        notifier=notifier,
        store=Store(),
        base_client=object(),
        directory_client=object(),
    )

    assert result.succeeded is False
    assert checks == [
        (
            settings.sales_plan_sync_receipt_path,
            settings.sales_plan_file_path,
        ),
        (
            settings.department1_sales_plan_sync_receipt_path,
            settings.department1_sales_plan_file_path,
        ),
    ]
    assert reader.sources == []
    assert len(notifier.failures) == 1


def test_run_uses_three_country_sources_and_combines_department1_sales(
    tmp_path,
):
    takeover_path = tmp_path / "takeover.csv"
    workbook = Workbook()
    workbook.active.append(["ASIN"])
    workbook.save(takeover_path)
    workbook.close()
    settings = Settings(
        "https://saihe.test",
        1536,
        "id",
        "secret",
        "https://feishu.test/hook",
        sales_plan_file_path=tmp_path / "department2.xlsx",
        department1_sales_plan_file_path=tmp_path / "europe.xlsx",
        tail_takeover_file_path=takeover_path,
        state_db_path=tmp_path / "state.db",
    )
    reader = Reader()
    overseas = Overseas()
    aida = Aida()
    jijia = Jijia()
    base = Base()
    notifier = Notifier()
    store = Store()

    result = run_multi_department(
        settings,
        NOW,
        reader=reader,
        saihe=Saihe(),
        overseas=overseas,
        aida=aida,
        jijia=jijia,
        notifier=notifier,
        store=store,
        base_client=base,
        directory_client=Directory(),
    )

    assert result.succeeded is True
    assert [
        (source.dataset_id, source.country, source.sheet_name, source.target_group)
        for source in reader.sources
    ] == [
        ("department2_us", "US", "总表", "目标"),
        ("department1_de", "DE", "派对DE", "预估单量-终版"),
        ("department1_de", "DE", "其他DE", "预估单量-终版"),
        ("department1_uk", "UK", "派对UK", "预估单量-终版"),
        ("department1_uk", "UK", "其他UK", "预估单量-终版"),
    ]
    assert aida.asins == ["US-ASIN"]
    assert jijia.asins == ["DE-ASIN", "UK-ASIN"]
    assert overseas.calls == [
        ("US", {"US-ASIN-SKU"}),
        ("DE", {"DE-ASIN-SKU"}),
        ("UK", {"UK-ASIN-SKU"}),
    ]
    assert [name for name, _ in base.tables] == [
        "库存预警-二部",
        "库存预警-一部DE",
        "库存预警-一部UK",
    ]
    assert notifier.department2[0][:2] == (0, "https://example.test/base")
    assert notifier.department1 == [(
        0, 0, "https://example.test/base", 0, 0, 0, 0
    )]
    assert notifier.failures == []


def test_mapped_group_queries_all_member_asins_and_displays_target(tmp_path):
    mapping_path = tmp_path / "mapping.xlsx"
    mapping_book = Workbook()
    mapping_sheet = mapping_book.active
    mapping_sheet.append([
        "产品编号", "产品编号-改（cos统一于一个编号）",
    ])
    mapping_sheet.append(["A1", "A2"])
    mapping_sheet.append(["A2", "A2"])
    mapping_sheet.append(["A3", "A2"])
    mapping_book.save(mapping_path)
    mapping_book.close()

    takeover_path = tmp_path / "takeover.csv"
    takeover_book = Workbook()
    takeover_book.active.append(["ASIN"])
    takeover_book.save(takeover_path)
    takeover_book.close()

    class MappedReader(Reader):
        def load_source(self, path, source):
            if source.dataset_id != "department2_us":
                return super().load_source(path, source)
            self.sources.append(source)
            return [
                SalesPlan(
                    ProductKey("ASIN-1", "A1"), "operator-A1", "product-A1",
                    {"2026-07": Decimal("10"), "2026-08": Decimal("10"), "2026-09": Decimal("10")},
                    (1,), source.dataset_id, source.country,
                ),
                SalesPlan(
                    ProductKey("ASIN-2", "A2"), "operator-A2", "product-A2",
                    {}, (2,), source.dataset_id, source.country,
                ),
                SalesPlan(
                    ProductKey("ASIN-3", "A3"), "operator-A3", "product-A3",
                    {}, (3,), source.dataset_id, source.country,
                ),
            ], []

    class MappedSaihe(Saihe):
        def __init__(self):
            self.asins = None

        def get_listing_stock(self, asins):
            self.asins = list(asins)
            mapped = [
                ListingStock(
                    ProductKey(asin, f"API-{index}"), index, 9, "Amazon-US",
                    Decimal("0"), Decimal("0"), Decimal("0"),
                )
                for index, asin in enumerate(
                    ("ASIN-1", "ASIN-2", "ASIN-3"), 1
                )
            ]
            return [*mapped, *super().get_listing_stock(
                [asin for asin in asins if asin not in {
                    "ASIN-1", "ASIN-2", "ASIN-3"
                }]
            )]

    settings = Settings(
        "https://saihe.test", 1536, "id", "secret",
        "https://feishu.test/hook",
        sales_plan_file_path=tmp_path / "department2.xlsx",
        department1_sales_plan_file_path=tmp_path / "europe.xlsx",
        sku_mapping_file_path=mapping_path,
        tail_takeover_file_path=takeover_path,
        state_db_path=tmp_path / "state.db",
    )
    saihe = MappedSaihe()
    aida = Aida()
    overseas = Overseas()
    base = CapturingBase()

    result = run_multi_department(
        settings, NOW, reader=MappedReader(), saihe=saihe,
        overseas=overseas, aida=aida, jijia=Jijia(),
        notifier=Notifier(), store=Store(), base_client=base,
        directory_client=CapturingDirectory(),
    )

    assert result.succeeded is True
    assert saihe.asins[:3] == ["ASIN-1", "ASIN-2", "ASIN-3"]
    assert aida.asins == ["ASIN-1", "ASIN-2", "ASIN-3"]
    assert overseas.calls[0] == (
        "US", {"API-1", "API-2", "API-3"}
    )
    fields = base.plans[0].creates[0]
    assert fields["ASIN"] == "ASIN-2"
    assert fields["自定义 SKU"] == "A2"
    assert fields["商品"] == "product-A2"
    assert fields["运营"] == [{"id": "ou-operator-A2"}]


def test_all_zero_mapped_group_is_inactive_before_external_queries():
    from app.multi_department import _active_query_plans

    mapped = SalesPlan(
        ProductKey("ASIN-2", "A2"), "operator", "product",
        {
            "2026-07": Decimal("0"),
            "2026-08": Decimal("0"),
            "2026-09": Decimal("0"),
        },
        (1, 2),
        aggregate_member_asins=("ASIN-1", "ASIN-2"),
    )

    assert _active_query_plans([mapped], "2026-07") == []


def test_tail_takeover_applies_to_all_tables_and_notification_maps(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
):
    import app.multi_department

    settings = Settings(
        "https://saihe.test",
        1536,
        "id",
        "secret",
        "https://feishu.test/hook",
        sales_plan_file_path=tmp_path / "department2.xlsx",
        department1_sales_plan_file_path=tmp_path / "europe.xlsx",
        tail_takeover_file_path=tmp_path / "takeover.csv",
        state_db_path=tmp_path / "state.db",
    )
    monkeypatch.setattr(
        app.multi_department,
        "load_tail_takeover_asins",
        lambda path: frozenset({"US-ASIN", "DE-ASIN", "UK-ASIN"}),
        raising=False,
    )
    notification_operator_maps = []
    real_build_notification_plan = app.multi_department.build_notification_plan

    def capture_notification_plan(run_id, pending, operator_ids, test_operator, **kwargs):
        notification_operator_maps.append(dict(operator_ids))
        return real_build_notification_plan(
            run_id, pending, operator_ids, test_operator, **kwargs
        )

    monkeypatch.setattr(
        app.multi_department,
        "build_notification_plan",
        capture_notification_plan,
    )
    base = CapturingBase()
    directory = CapturingDirectory()
    notifier = Notifier()

    result = run_multi_department(
        settings,
        NOW,
        reader=Reader(),
        saihe=ShortageSaihe(),
        overseas=Overseas(),
        aida=Aida(),
        jijia=Jijia(),
        notifier=notifier,
        store=Store(),
        base_client=base,
        directory_client=directory,
    )

    assert result.succeeded is True
    assert "张京涛" in directory.names
    assert len(base.plans) == 3
    assert [
        [record["运营"] for record in plan.creates]
        for plan in base.plans
    ] == [
        [[{"id": "ou-department2_us-operator"}], [{"id": "ou-张京涛"}]],
        [[{"id": "ou-department1_de-operator"}], [{"id": "ou-张京涛"}]],
        [[{"id": "ou-department1_uk-operator"}], [{"id": "ou-张京涛"}]],
    ]
    assert "张京涛" not in notification_operator_maps[0]
    assert "张京涛" not in notification_operator_maps[1]
    assert notification_operator_maps[2] == {"张京涛": "ou-张京涛"}
    # Group cards count shortage products, even when there are no pending
    # records on readback, and do not count the extra takeover copies.
    assert notifier.department2[0][0] == 1
    assert notifier.department1[0][:2] == (1, 1)


def test_invalid_tail_takeover_file_fails_before_base_calls(
    tmp_path,
):
    settings = Settings(
        "https://saihe.test",
        1536,
        "id",
        "secret",
        "https://feishu.test/hook",
        sales_plan_file_path=tmp_path / "department2.xlsx",
        department1_sales_plan_file_path=tmp_path / "europe.xlsx",
        tail_takeover_file_path=tmp_path / "missing.csv",
        state_db_path=tmp_path / "state.db",
    )
    base = CapturingBase()
    notifier = Notifier()

    result = run_multi_department(
        settings,
        NOW,
        reader=Reader(),
        saihe=ShortageSaihe(),
        overseas=Overseas(),
        aida=Aida(),
        jijia=Jijia(),
        notifier=notifier,
        store=Store(),
        base_client=base,
        directory_client=CapturingDirectory(),
    )

    assert result.succeeded is False
    assert base.tables == []
    assert base.plans == []
    assert len(notifier.failures) == 1
