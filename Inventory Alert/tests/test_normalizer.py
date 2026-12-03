from datetime import datetime
from decimal import Decimal

import pytest


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(1200, Decimal("1200")), (" 1200 ", Decimal("1200")), (11242.5, Decimal("11242.5"))],
)
def test_normalize_decimal(raw, expected):
    from app.normalizer import normalize_decimal

    assert normalize_decimal(raw) == expected


@pytest.mark.parametrize("raw", [None, "", -1, True, float("nan")])
def test_normalize_decimal_rejects_invalid_values(raw):
    from app.normalizer import NormalizationError, normalize_decimal

    with pytest.raises(NormalizationError):
        normalize_decimal(raw)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("2026.8", "2026-08"), ("2026-08", "2026-08"), (datetime(2026, 9, 1), "2026-09")],
)
def test_normalize_month_header(raw, expected):
    from app.normalizer import normalize_month_header

    assert normalize_month_header(raw) == expected

