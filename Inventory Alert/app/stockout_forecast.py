from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, ROUND_CEILING


SYSTEM_NOTICE = "目前日均销量低于当月目标，可能不会断货"


@dataclass(frozen=True, slots=True)
class StockoutForecast:
    estimated_stockout_date: date | None
    system_notice: str


def _days_in_month(value: date) -> int:
    return monthrange(value.year, value.month)[1]


def _next_month_start(value: date) -> date:
    if value.month == 12:
        return date(value.year + 1, 1, 1)
    return date(value.year, value.month + 1, 1)


def _depletion_date(
    start: date,
    days: int,
    stock: Decimal,
    daily_sales: Decimal,
) -> date | None:
    if daily_sales <= 0 or stock > daily_sales * days:
        return None
    days_needed = int(
        (stock / daily_sales).to_integral_value(
            rounding=ROUND_CEILING
        )
    )
    return start + timedelta(days=max(0, days_needed - 1))


def forecast_stockout(
    run_date: date,
    support_stock: Decimal,
    current_month_sales: Decimal,
    current_target: Decimal,
    next_target: Decimal,
    following_target: Decimal = Decimal("0"),
) -> StockoutForecast:
    if support_stock <= 0:
        return StockoutForecast(run_date, "")

    current_days = _days_in_month(run_date)
    completed_days = run_date.day - 1
    target_daily_sales = current_target / current_days
    current_daily_sales = (
        current_month_sales / completed_days
        if completed_days
        else target_daily_sales
    )
    remaining_current_days = current_days - run_date.day + 1
    stockout_date = _depletion_date(
        run_date,
        remaining_current_days,
        support_stock,
        current_daily_sales,
    )
    if stockout_date is not None:
        return StockoutForecast(stockout_date, "")

    remaining_stock = support_stock - (
        current_daily_sales * remaining_current_days
    )
    next_start = _next_month_start(run_date)
    next_days = _days_in_month(next_start)
    next_daily_sales = next_target / next_days
    stockout_date = _depletion_date(
        next_start,
        next_days,
        remaining_stock,
        next_daily_sales,
    )
    if stockout_date is not None:
        return StockoutForecast(stockout_date, "")

    remaining_stock -= next_daily_sales * next_days
    following_start = _next_month_start(next_start)
    following_days = _days_in_month(following_start)
    following_daily_sales = following_target / following_days
    stockout_date = _depletion_date(
        following_start,
        following_days,
        remaining_stock,
        following_daily_sales,
    )
    if stockout_date is not None:
        return StockoutForecast(stockout_date, "")

    actual_daily_sales = (
        current_month_sales / completed_days
        if completed_days
        else None
    )
    system_notice = (
        SYSTEM_NOTICE
        if (
            actual_daily_sales is not None
            and actual_daily_sales < target_daily_sales
        )
        else ""
    )
    return StockoutForecast(None, system_notice)
