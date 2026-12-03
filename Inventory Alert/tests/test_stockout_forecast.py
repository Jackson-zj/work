from datetime import date
from decimal import Decimal


def forecast(
    run_date: date,
    support: str,
    sales: str,
    current_target: str,
    next_target: str,
):
    from app.stockout_forecast import forecast_stockout

    return forecast_stockout(
        run_date,
        Decimal(support),
        Decimal(sales),
        Decimal(current_target),
        Decimal(next_target),
    )


def test_processing_day_is_first_consumption_day():
    result = forecast(date(2026, 8, 4), "10", "9", "93", "0")

    assert result.estimated_stockout_date == date(2026, 8, 7)


def test_first_day_uses_current_target_daily_average():
    result = forecast(date(2026, 8, 1), "2", "0", "31", "0")

    assert result.estimated_stockout_date == date(2026, 8, 2)
    assert result.system_notice == ""


def test_stockout_can_cross_into_next_month():
    result = forecast(date(2026, 8, 30), "5", "58", "62", "30")

    assert result.estimated_stockout_date == date(2026, 9, 1)


def test_exact_month_end_depletion_is_month_end_stockout():
    result = forecast(date(2026, 8, 30), "4", "58", "62", "30")

    assert result.estimated_stockout_date == date(2026, 8, 31)


def test_zero_support_is_out_on_processing_date():
    result = forecast(date(2026, 8, 4), "0", "0", "0", "0")

    assert result.estimated_stockout_date == date(2026, 8, 4)


def test_zero_daily_sales_carries_stock_without_division_error():
    result = forecast(date(2026, 8, 4), "10", "0", "0", "0")

    assert result.estimated_stockout_date is None
    assert result.system_notice == ""


def test_covering_next_month_leaves_date_blank_and_sets_notice():
    result = forecast(date(2026, 8, 4), "59", "3", "93", "30")

    assert result.estimated_stockout_date is None
    assert result.system_notice == "目前日均销量低于当月目标，可能不会断货"


def test_notice_clears_when_actual_daily_sales_reaches_target():
    result = forecast(date(2026, 8, 4), "115", "9", "93", "30")

    assert result.estimated_stockout_date is None
    assert result.system_notice == ""


def test_notice_clears_when_stockout_enters_forecast_horizon():
    result = forecast(date(2026, 8, 4), "10", "3", "93", "30")

    assert result.estimated_stockout_date == date(2026, 8, 13)
    assert result.system_notice == ""


def test_stockout_can_enter_third_month_across_year_boundary():
    from app.stockout_forecast import forecast_stockout

    result = forecast_stockout(
        date(2026, 12, 31),
        Decimal("34"),
        Decimal("0"),
        Decimal("0"),
        Decimal("31"),
        Decimal("28"),
    )

    assert result.estimated_stockout_date == date(2027, 2, 3)
