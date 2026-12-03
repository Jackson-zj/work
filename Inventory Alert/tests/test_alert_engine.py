from datetime import date
from decimal import Decimal

from app.models import ListingStock, ProductKey, SalesPlan


KEY = ProductKey("B0192VWSSY", "WD0000008")


def plan(targets, country="US", dataset_id="department2_us"):
    targets = dict(targets)
    if targets:
        last_month = max(targets)
        year, month = map(int, last_month.split("-"))
        following = f"{year + (month == 12):04d}-{1 if month == 12 else month + 1:02d}"
        targets.setdefault(following, 0)
    return SalesPlan(
        KEY,
        "沈涛",
        "48片叠叠高",
        {k: Decimal(str(v)) for k, v in targets.items()},
        (3,),
        dataset_id,
        country,
    )


def stock(available=0, delivering=0, purchasing=0, listing_id=1,
          country_name="Amazon-US", client_sku="WD0000008"):
    key = ProductKey(KEY.asin, client_sku)
    return ListingStock(key, listing_id, 9, country_name, *(Decimal(str(v)) for v in (available, delivering, purchasing)))


def test_support_stock_includes_all_three_buckets():
    from app.alert_engine import evaluate_inventory
    result, issues = evaluate_inventory([plan({"2026-08": 80, "2026-09": 90})], [stock(100, 40, 10)], "2026-08")
    assert issues == []
    assert result[0].support_stock == Decimal("150")
    assert result[0].shortage == Decimal("20")


def test_evaluation_includes_in_transit_and_stockout_forecast():
    from app.alert_engine import evaluate_inventory

    result, issues = evaluate_inventory(
        [plan({"2026-08": 93, "2026-09": 0})],
        [stock(5, 3, 2)],
        "2026-08",
        {KEY.asin: Decimal("9")},
        run_date=date(2026, 8, 4),
    )

    assert issues == []
    assert result[0].in_transit_stock == Decimal("5")
    assert result[0].support_stock == Decimal("10")
    assert result[0].estimated_stockout_date == date(2026, 8, 7)
    assert result[0].system_notice == ""


def test_support_stock_includes_overseas_inventory_for_listing_skus():
    from app.alert_engine import evaluate_inventory

    result, issues = evaluate_inventory(
        [plan({"2026-08": 100, "2026-09": 100})],
        [
            stock(
                10,
                20,
                30,
                country_name="Amazon-US",
                client_sku="SKU-A",
            ),
            stock(
                5,
                6,
                7,
                listing_id=2,
                country_name="Amazon-US",
                client_sku="SKU-B",
            ),
        ],
        "2026-08",
        overseas_inventory_by_sku={
            "SKU-A": Decimal("40"),
            "SKU-B": Decimal("9"),
        },
    )

    assert issues == []
    assert result[0].overseas_inventory == Decimal("49")
    assert result[0].support_stock == Decimal("127")
    assert result[0].shortage == Decimal("73")


def test_july_run_uses_july_and_august_targets():
    from app.alert_engine import evaluate_inventory

    result, issues = evaluate_inventory(
        [plan({"2026-07": 1200, "2026-08": 14000})],
        [stock(13000)],
        "2026-07",
    )

    assert issues == []
    assert result[0].current_target == Decimal("1200")
    assert result[0].next_target == Decimal("14000")
    assert result[0].required_stock == Decimal("15200")
    assert result[0].shortage == Decimal("2200")


def test_current_month_sales_reduce_shortage_with_zero_floor():
    from app.alert_engine import evaluate_inventory

    result, issues = evaluate_inventory(
        [plan({"2026-07": 100, "2026-08": 100})],
        [stock(80)],
        "2026-07",
        {KEY.asin: Decimal("50")},
    )

    assert issues == []
    assert result[0].current_month_sales == Decimal("50")
    assert result[0].shortage == Decimal("70")

    covered, _ = evaluate_inventory(
        [plan({"2026-07": 100, "2026-08": 100})],
        [stock(180)],
        "2026-07",
        {KEY.asin: Decimal("50")},
    )
    assert covered[0].shortage == Decimal("0")


def test_inventory_requirement_includes_third_month():
    from app.alert_engine import evaluate_inventory

    result, issues = evaluate_inventory(
        [plan({"2026-12": 100, "2027-01": 200, "2027-02": 300})],
        [stock(250)],
        "2026-12",
    )

    assert issues == []
    assert result[0].following_month == "2027-02"
    assert result[0].following_target == Decimal("300")
    assert result[0].required_stock == Decimal("600")
    assert result[0].shortage == Decimal("350")


def test_missing_third_month_is_silently_skipped():
    from app.alert_engine import evaluate_inventory

    result, issues = evaluate_inventory(
        [SalesPlan(
            KEY, "沈涛", "48片叶片", {
                "2026-08": Decimal("100"),
                "2026-09": Decimal("200"),
            }, (3,),
        )],
        [stock(10)],
        "2026-08",
    )

    assert result == []
    assert issues == []


def test_equal_stock_is_not_shortage():
    from app.alert_engine import evaluate_inventory
    result, _ = evaluate_inventory([plan({"2026-08": 80, "2026-09": 70})], [stock(150)], "2026-08")
    assert result[0].is_shortage is False


def test_missing_next_month_is_silently_skipped():
    from app.alert_engine import evaluate_inventory

    result, issues = evaluate_inventory([plan({"2026-12": 100})], [stock(10)], "2026-12")

    assert result == []
    assert issues == []


def test_missing_current_month_is_silently_skipped():
    from app.alert_engine import evaluate_inventory

    result, issues = evaluate_inventory([plan({"2026-09": 100})], [stock(10)], "2026-08")

    assert result == []
    assert issues == []


def test_listing_matches_by_asin_when_plan_sku_differs():
    from app.alert_engine import evaluate_inventory

    different_plan = SalesPlan(
        ProductKey(KEY.asin, "PLAN-SKU"), "沈湛", "48片叠叠高",
        {"2026-08": Decimal("80"), "2026-09": Decimal("70"), "2026-10": Decimal("0")}, (3,),
    )
    result, issues = evaluate_inventory([different_plan], [stock(client_sku="API-SKU")], "2026-08")

    assert issues == []
    assert result[0].listing.key.client_sku == "API-SKU"


def test_mapped_plan_sums_member_listing_sales_and_overseas_inventory():
    from app.alert_engine import evaluate_inventory

    aggregate = SalesPlan(
        ProductKey("ASIN-2", "A2"),
        "operator-A2",
        "product-A2",
        {
            "2026-08": Decimal("100"),
            "2026-09": Decimal("100"),
            "2026-10": Decimal("100"),
        },
        (1, 2, 3),
        aggregate_member_asins=("ASIN-1", "ASIN-2", "ASIN-3"),
    )
    listings = [
        ListingStock(
            ProductKey("ASIN-1", "API-1"), 1, 9, "Amazon-US",
            Decimal("10"), Decimal("2"), Decimal("3"),
        ),
        ListingStock(
            ProductKey("ASIN-2", "API-2"), 2, 9, "Amazon-US",
            Decimal("20"), Decimal("4"), Decimal("5"),
        ),
        ListingStock(
            ProductKey("ASIN-3", "API-3"), 3, 9, "Amazon-US",
            Decimal("30"), Decimal("6"), Decimal("7"),
        ),
    ]

    values, issues = evaluate_inventory(
        [aggregate],
        listings,
        "2026-08",
        {
            "ASIN-1": Decimal("11"),
            "ASIN-2": Decimal("12"),
            "ASIN-3": Decimal("13"),
        },
        {
            "API-1": Decimal("1"),
            "API-2": Decimal("2"),
            "API-3": Decimal("3"),
        },
        run_date=date(2026, 8, 4),
    )

    assert issues == []
    assert len(values) == 1
    value = values[0]
    assert value.plan.key == ProductKey("ASIN-2", "A2")
    assert value.listing.key == ProductKey("ASIN-2", "A2")
    assert value.inventory_client_skus == ("API-1", "API-2", "API-3")
    assert value.listing.available_inventory == Decimal("60")
    assert value.in_transit_stock == Decimal("27")
    assert value.overseas_inventory == Decimal("6")
    assert value.current_month_sales == Decimal("36")
    assert value.support_stock == Decimal("93")
    assert value.shortage == Decimal("171")


def test_missing_online_listing_is_skipped_without_data_issue():
    from app.alert_engine import evaluate_inventory

    result, issues = evaluate_inventory(
        [plan({"2026-08": 80, "2026-09": 70})], [], "2026-08"
    )

    assert issues == []
    assert result == []


def test_same_country_listings_sum_each_inventory_bucket():
    from app.alert_engine import evaluate_inventory

    result, issues = evaluate_inventory(
        [plan({"2026-08": 80, "2026-09": 70})],
        [stock(10, 3, 2, 1, "Amazon-US", "SKU-B"),
         stock(20, 4, 1, 2, "Amazon US", "SKU-A")],
        "2026-08",
    )

    assert issues == []
    assert result[0].listing.available_inventory == Decimal("30")
    assert result[0].listing.delivering == Decimal("7")
    assert result[0].listing.purchasing == Decimal("3")
    assert result[0].support_stock == Decimal("40")
    assert result[0].listing.key.client_sku == "SKU-A, SKU-B"


def test_country_parser_uses_penultimate_token_when_last_is_not_country():
    from app.alert_engine import evaluate_inventory

    result, issues = evaluate_inventory(
        [plan({"2026-08": 10, "2026-09": 10})],
        [stock(5, listing_id=1, country_name="Amazon-US Store"),
         stock(6, listing_id=2, country_name="Shop US Warehouse")],
        "2026-08",
    )

    assert issues == []
    assert result[0].listing.available_inventory == Decimal("11")


def test_unparseable_country_is_issue_for_multiple_listings():
    from app.alert_engine import evaluate_inventory

    result, issues = evaluate_inventory(
        [plan({"2026-08": 10, "2026-09": 10})],
        [stock(5, listing_id=1, country_name="Amazon North America"),
         stock(5, listing_id=2, country_name="Amazon-US")],
        "2026-08",
    )

    assert result == []
    assert issues[0].code == "INVALID_ORDER_SOURCE_COUNTRY"


def test_dataset_uses_only_listing_from_its_country():
    from app.alert_engine import evaluate_inventory

    result, issues = evaluate_inventory(
        [plan(
            {"2026-08": 80, "2026-09": 70},
            country="DE",
            dataset_id="department1_de",
        )],
        [stock(30, 5, 1, 1, "Amazon-US", "SKU-US"),
         stock(30, 20, 2, 2, "Amazon-DE", "SKU-DE"),
         stock(30, 10, 3, 3, "Amazon UK", "SKU-UK")],
        "2026-08",
    )

    assert issues == []
    assert result[0].listing.available_inventory == Decimal("30")
    assert result[0].listing.delivering == Decimal("20")
    assert result[0].listing.purchasing == Decimal("2")
    assert result[0].support_stock == Decimal("52")
    assert result[0].listing.key.client_sku == "SKU-DE"


def test_other_country_listing_does_not_create_shared_warehouse_issue():
    from app.alert_engine import evaluate_inventory

    result, issues = evaluate_inventory(
        [plan({"2026-08": 80, "2026-09": 70})],
        [stock(30, listing_id=1, country_name="Amazon-US"),
         stock(31, listing_id=2, country_name="Amazon-DE")],
        "2026-08",
    )

    assert issues == []
    assert result[0].listing.order_source_name == "Amazon-US"
    assert result[0].listing.available_inventory == Decimal("30")
