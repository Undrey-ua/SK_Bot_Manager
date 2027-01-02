from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class DateRange:
    start: date
    end: date
    label: str


def month_range(year: int, month: int) -> DateRange:
    start = date(year, month, 1)
    if month == 12:
        end = date(year + 1, 1, 1)
    else:
        end = date(year, month + 1, 1)
    return DateRange(start, end, f"{month:02d}.{year}")


def quarter_range(year: int, quarter: int) -> DateRange:
    start_month = (quarter - 1) * 3 + 1
    start = date(year, start_month, 1)
    if start_month == 10:
        end = date(year + 1, 1, 1)
    else:
        end = date(year, start_month + 3, 1)
    return DateRange(start, end, f"Q{quarter} {year}")


def halfyear_range(year: int, half: int) -> DateRange:
    """half=1: січень–червень, half=2: липень–грудень."""
    if half == 1:
        return DateRange(date(year, 1, 1), date(year, 7, 1), f"I півр. {year}")
    return DateRange(date(year, 7, 1), date(year + 1, 1, 1), f"II півр. {year}")


def year_range(year: int) -> DateRange:
    return DateRange(date(year, 1, 1), date(year + 1, 1, 1), str(year))


def prev_month_range(year: int, month: int) -> DateRange:
    if month == 1:
        return month_range(year - 1, 12)
    return month_range(year, month - 1)


def prev_quarter_range(year: int, quarter: int) -> DateRange:
    if quarter == 1:
        return quarter_range(year - 1, 4)
    return quarter_range(year, quarter - 1)


def prev_year_range(year: int) -> DateRange:
    return year_range(year - 1)


def prev_halfyear_range(year: int, half: int) -> DateRange:
    if half == 1:
        return halfyear_range(year - 1, 2)
    return halfyear_range(year, 1)


def previous_period_range(kind: str, period: DateRange) -> DateRange:
    start = period.start
    if kind == "quarter":
        quarter = (start.month - 1) // 3 + 1
        return prev_quarter_range(start.year, quarter)
    if kind == "halfyear":
        half = 1 if start.month <= 6 else 2
        return prev_halfyear_range(start.year, half)
    if kind == "year":
        return prev_year_range(start.year)
    return prev_month_range(start.year, start.month)


def history_period_ranges(kind: str, report: DateRange, count: int) -> list[DateRange]:
    """Періоди історії, що закінчуються періодом звіту. Найстаріший — перший."""
    if count <= 0:
        return []
    ranges = [report]
    current = report
    for _ in range(count - 1):
        current = previous_period_range(kind, current)
        ranges.append(current)
    ranges.reverse()
    return ranges


def current_month_range(today: date | None = None) -> DateRange:
    today = today or date.today()
    return month_range(today.year, today.month)


def completed_months_range(months: int, today: date | None = None) -> DateRange:
    """Останні `months` повних календарних місяців, без поточного незавершеного."""
    today = today or date.today()
    end = date(today.year, today.month, 1)
    start_m = end.month - months
    start_y = end.year
    while start_m < 1:
        start_m += 12
        start_y -= 1
    return DateRange(
        date(start_y, start_m, 1),
        end,
        f"останні {months} повних міс.",
    )


def rolling_months_range(months: int, today: date | None = None) -> DateRange:
    """Поточний місяць і (months - 1) попередніх, з 1-го числа."""
    today = today or date.today()
    y, m = today.year, today.month
    start_m = m - (months - 1)
    start_y = y
    while start_m < 1:
        start_m += 12
        start_y -= 1
    start = date(start_y, start_m, 1)
    if m == 12:
        end = date(y + 1, 1, 1)
    else:
        end = date(y, m + 1, 1)
    return DateRange(start, end, f"останні {months} міс.")


def months_in_range(span: DateRange) -> list[DateRange]:
    """Календарні місяці всередині span: start включно, end виключно."""
    months: list[DateRange] = []
    year, month = span.start.year, span.start.month
    while True:
        current = month_range(year, month)
        if current.start >= span.end:
            break
        months.append(current)
        if month == 12:
            year += 1
            month = 1
        else:
            month += 1
    return months
