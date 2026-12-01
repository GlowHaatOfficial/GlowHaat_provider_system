"""Small date/decimal helpers shared across apps."""

from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal


def add_months(value: date, months: int) -> date:
    """Add whole months, clamping the day to the end of the target month."""
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def add_business_days(value: date, days: int) -> date:
    """T+N settlement date, skipping Friday/Saturday (Bangladesh weekend)."""
    weekend = {calendar.FRIDAY, calendar.SATURDAY}
    result = value
    remaining = days
    while remaining > 0:
        result += timedelta(days=1)
        if result.weekday() not in weekend:
            remaining -= 1
    return result


def money(value) -> Decimal:
    """Quantize to two decimal places with half-up rounding."""
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def percent_of(amount, percent) -> Decimal:
    return money(Decimal(amount) * Decimal(percent) / Decimal(100))


def overlaps(start_a: datetime, end_a: datetime, start_b: datetime, end_b: datetime) -> bool:
    """Half-open interval overlap: [start, end)."""
    return start_a < end_b and start_b < end_a
