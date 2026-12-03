from __future__ import annotations

import math
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation


class NormalizationError(ValueError):
    pass


def normalize_decimal(value: object) -> Decimal:
    if value is None or isinstance(value, bool):
        raise NormalizationError("value is not a non-negative number")
    text = str(value).strip()
    if not text:
        raise NormalizationError("value is blank")
    try:
        number = Decimal(text)
    except InvalidOperation as exc:
        raise NormalizationError(f"invalid number: {text}") from exc
    if not number.is_finite() or number < 0:
        raise NormalizationError("value is not a finite non-negative number")
    return number


def normalize_month_header(value: object) -> str | None:
    if isinstance(value, (date, datetime)):
        return f"{value.year:04d}-{value.month:02d}"
    match = re.fullmatch(r"\s*(\d{4})[.\-/](\d{1,2})\s*", str(value or ""))
    if not match:
        return None
    year, month = map(int, match.groups())
    if not 1 <= month <= 12:
        return None
    return f"{year:04d}-{month:02d}"


def normalize_asin(value: object) -> str:
    return str(value or "").strip().upper()


def normalize_client_sku(value: object) -> str:
    return str(value or "").strip()

