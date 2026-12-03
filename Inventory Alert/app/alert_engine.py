from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from datetime import date
from decimal import Decimal
import re

from app.models import DataIssue, InventoryEvaluation, ListingStock, ProductKey, SalesPlan
from app.stockout_forecast import forecast_stockout


def next_month(month: str) -> str:
    year, number = map(int, month.split("-"))
    if number == 12:
        return f"{year + 1:04d}-01"
    return f"{year:04d}-{number + 1:02d}"


def evaluate_inventory(
    plans: list[SalesPlan],
    listings: list[ListingStock],
    current_month: str,
    current_month_sales: dict[str, Decimal] | None = None,
    overseas_inventory_by_sku: dict[str, Decimal] | None = None,
    run_date: date | None = None,
) -> tuple[list[InventoryEvaluation], list[DataIssue]]:
    current_month_sales = current_month_sales or {}
    overseas_inventory_by_sku = (
        overseas_inventory_by_sku or {}
    )
    listing_index: dict[str, list[ListingStock]] = defaultdict(list)
    for listing in listings:
        listing_index[listing.key.asin].append(listing)
    following_month = next_month(current_month)
    third_month = next_month(following_month)
    if run_date is None:
        year, month = map(int, current_month.split("-"))
        run_date = date(year, month, 1)
    evaluations: list[InventoryEvaluation] = []
    issues: list[DataIssue] = []
    for plan in plans:
        member_asins = (
            plan.aggregate_member_asins or (plan.key.asin,)
        )
        candidates = [
            listing
            for asin in member_asins
            for listing in listing_index.get(asin, [])
        ]
        matches = [
            listing
            for listing in candidates
            if (
                (country := _country_code(
                    listing.order_source_name
                ))
                is None
                or country == plan.country
            )
        ]
        if not matches:
            continue
        else:
            listing, merge_issue = _merge_listings(matches, plan)
            if merge_issue:
                issues.append(merge_issue)
                continue
        assert listing is not None
        if any(month not in plan.monthly_targets for month in (
            current_month, following_month, third_month
        )):
            continue
        current_target = plan.monthly_targets[current_month]
        next_target = plan.monthly_targets[following_month]
        following_target = plan.monthly_targets[third_month]
        required = current_target + next_target + following_target
        listing_skus = {
            value.strip()
            for value in listing.key.client_sku.split(",")
            if value.strip()
        }
        overseas_inventory = sum(
            (
                overseas_inventory_by_sku.get(
                    sku, Decimal("0")
                )
                for sku in listing_skus
            ),
            Decimal("0"),
        )
        if plan.aggregate_member_asins:
            listing = replace(listing, key=plan.key)
        support = (
            listing.available_inventory
            + listing.delivering
            + listing.purchasing
            + overseas_inventory
        )
        sales = sum(
            (
                current_month_sales.get(asin, Decimal("0"))
                for asin in member_asins
            ),
            Decimal("0"),
        )
        shortage = max(Decimal("0"), required - support - sales)
        forecast = forecast_stockout(
            run_date,
            support,
            sales,
            current_target,
            next_target,
            following_target,
        )
        evaluations.append(InventoryEvaluation(
            plan, listing, current_month, following_month, current_target, next_target,
            required,
            support,
            shortage,
            sales,
            overseas_inventory,
            listing.delivering + listing.purchasing,
            forecast.estimated_stockout_date,
            forecast.system_notice,
            third_month,
            following_target,
            tuple(sorted(listing_skus)),
        ))
    return evaluations, issues


def _country_code(order_source_name: str) -> str | None:
    parts = [part for part in re.split(r"[-\s]+", order_source_name.strip()) if part]
    for part in reversed(parts[-2:]):
        if re.fullmatch(r"[A-Z]{2}", part):
            return part
    return None


def _support_stock(listing: ListingStock) -> Decimal:
    return listing.available_inventory + listing.delivering + listing.purchasing


def _listing_details(listing: ListingStock, country: str | None) -> dict[str, object]:
    return {
        "listingID": listing.listing_id,
        "orderSourceID": listing.order_source_id,
        "orderSourceName": listing.order_source_name,
        "country": country,
        "availableInventory": listing.available_inventory,
        "delivering": listing.delivering,
        "purchasing": listing.purchasing,
        "supportStock": _support_stock(listing),
    }


def _merge_listings(
    matches: list[ListingStock], plan: SalesPlan
) -> tuple[ListingStock | None, DataIssue | None]:
    if len(matches) == 1:
        return matches[0], None

    ordered = sorted(matches, key=lambda item: (item.listing_id, item.key.client_sku))
    countries = [_country_code(item.order_source_name) for item in ordered]
    api_skus = ", ".join(sorted({item.key.client_sku for item in ordered if item.key.client_sku}))
    merged_key = ProductKey(plan.key.asin, api_skus)
    if any(country is None for country in countries):
        return None, DataIssue(
            "INVALID_ORDER_SOURCE_COUNTRY",
            "多条Listing的OrderSourceName无法解析国家缩写",
            merged_key,
            plan.source_rows,
            {"listings": [_listing_details(item, country)
                          for item, country in zip(ordered, countries)]},
        )

    if len(set(countries)) == 1:
        return ListingStock(
            merged_key,
            ordered[0].listing_id,
            ordered[0].order_source_id,
            ", ".join(dict.fromkeys(item.order_source_name for item in ordered)),
            sum((item.available_inventory for item in ordered), Decimal("0")),
            sum((item.delivering for item in ordered), Decimal("0")),
            sum((item.purchasing for item in ordered), Decimal("0")),
        ), None

    if len({item.available_inventory for item in ordered}) != 1:
        return None, DataIssue(
            "SHARED_WAREHOUSE_INVENTORY_CONFLICT",
            "跨国家Listing的可用库存不一致，无法确认是否共用仓库",
            merged_key,
            plan.source_rows,
            {"listings": [_listing_details(item, country)
                          for item, country in zip(ordered, countries)]},
        )

    selected = max(ordered, key=lambda item: (_support_stock(item), -item.listing_id))
    return replace(selected, key=merged_key), None
