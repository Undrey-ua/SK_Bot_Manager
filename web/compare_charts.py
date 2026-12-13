"""Дані для діаграм порівняльної аналітики."""

from __future__ import annotations

import math
from decimal import Decimal
from typing import TYPE_CHECKING

from web.utils import format_qty, uk_month_name

if TYPE_CHECKING:
    from web.services.analytics import CompareRow
    from web.services.client_activity_category import ActivitySegmentCounts
else:
    ActivitySegmentCounts = object  # noqa: N816


def compare_totals_row(rows: list[CompareRow]) -> CompareRow | None:
    for row in rows:
        if row.label == "Разом":
            return row
    return None


def build_compare_bar_items(
    rows: list[CompareRow],
    *,
    limit: int = 10,
    exclude: frozenset[str] = frozenset({"Разом"}),
) -> list[dict[str, float | str | None]]:
    filtered = [r for r in rows if r.label not in exclude and not r.detail]
    filtered.sort(
        key=lambda r: max(float(r.current), float(r.previous)),
        reverse=True,
    )
    filtered = filtered[:limit]
    if not filtered:
        return []

    max_val = max(
        max(float(r.current), float(r.previous)) for r in filtered
    )
    if max_val <= 0:
        max_val = 1.0

    items: list[dict[str, float | str | None]] = []
    for row in filtered:
        base = float(row.previous)
        report = float(row.current)
        items.append(
            {
                "label": row.label,
                "base": base,
                "report": report,
                "base_pct": base / max_val * 100,
                "report_pct": report / max_val * 100,
                "delta": report - base,
                "pct": row.pct,
            }
        )
    return items


def _relative_pct(previous: float | int, current: float | int) -> float | None:
    prev = float(previous)
    cur = float(current)
    if prev == 0:
        if cur == 0:
            return 0.0
        return None
    return (cur - prev) / prev * 100


def build_compare_activity_detail_view(detail) -> dict[str, object]:
    from web.services.analytics import ActivityPeriodSnapshot, CompareActivityDetail

    if not isinstance(detail, CompareActivityDetail):
        raise TypeError("detail must be CompareActivityDetail")

    def snap_row(period: ActivityPeriodSnapshot) -> dict[str, float | int | str]:
        return {
            "label": period.label,
            "total_tt": period.total_tt,
            "worked_tt": period.worked_tt,
            "conversion_tt": round(period.conversion_tt_pct, 1),
            "total_stands": period.total_stands,
            "worked_stands": period.worked_stands,
            "conversion_stands": round(period.conversion_stands_pct, 1),
        }

    base = detail.base
    report = detail.report
    return {
        "base": snap_row(base),
        "report": snap_row(report),
        "delta_total_tt": report.total_tt - base.total_tt,
        "delta_total_tt_pct": _relative_pct(base.total_tt, report.total_tt),
        "delta_total_stands": report.total_stands - base.total_stands,
        "delta_total_stands_pct": _relative_pct(base.total_stands, report.total_stands),
        "delta_conversion_tt_pp": round(
            report.conversion_tt_pct - base.conversion_tt_pct, 1
        ),
        "delta_conversion_stands_pp": round(
            report.conversion_stands_pct - base.conversion_stands_pct, 1
        ),
    }


def compare_kpi_bar_items(rows: list[CompareRow]) -> list[dict[str, float | str | None]]:
    if not rows:
        return []

    max_val = max(
        max(float(r.current), float(r.previous)) for r in rows
    )
    if max_val <= 0:
        max_val = 1.0

    short_labels = {
        "Кількість торгових точок, що спрацювали": "Торгові точки",
        "Кількість стендів, що спрацювали": "Стенди",
    }
    items: list[dict[str, float | str | None]] = []
    for row in rows:
        base = float(row.previous)
        report = float(row.current)
        items.append(
            {
                "label": short_labels.get(row.label, row.label),
                "base": base,
                "report": report,
                "delta": report - base,
                "base_pct": base / max_val * 100,
                "report_pct": report / max_val * 100,
                "pct": row.pct,
            }
        )
    return items


def total_bar_heights(base: Decimal, report: Decimal) -> tuple[float, float]:
    base_f = float(base)
    report_f = float(report)
    peak = max(base_f, report_f, 1.0)
    return base_f / peak * 100, report_f / peak * 100


def build_activity_stack_rows(
    base,
    report,
    *,
    base_label: str,
    report_label: str,
) -> list[dict[str, float | str | int]]:
    """Два рядки (базовий / звіт) зі стеком A/B/C/X для порівняльної аналітики."""

    def row(title: str, counts, side: str) -> dict[str, float | str | int]:
        total = max(counts.total, 1)
        return {
            "title": title,
            "side": side,
            "total": counts.total,
            "a": counts.a,
            "b": counts.b,
            "c": counts.c,
            "x": counts.x,
            "a_pct": counts.a / total * 100,
            "b_pct": counts.b / total * 100,
            "c_pct": counts.c / total * 100,
            "x_pct": counts.x / total * 100,
        }

    return [
        row(base_label, base, "base"),
        row(report_label, report, "report"),
    ]


_MONTH_SHORT = (
    "січ",
    "лют",
    "бер",
    "кві",
    "тра",
    "чер",
    "лип",
    "сер",
    "вер",
    "жов",
    "лис",
    "гру",
)


def _nice_axis_max(value: float) -> float:
    if value <= 0:
        return 1.0
    exponent = math.floor(math.log10(value))
    base = 10**exponent
    for step in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        nice = step * base
        if nice >= value:
            return nice
    return 10 * base


def _axis_qty(value: float) -> str:
    if value <= 0:
        return "0"
    if value >= 10:
        return f"{value:.0f}"
    return f"{value:.1f}"


def _period_caption(months: list[tuple[object, Decimal]]) -> str:
    if not months:
        return ""
    first = months[0][0].start
    last = months[-1][0].start
    return (
        f"{uk_month_name(first.month).lower()} {first.year}"
        f" — {uk_month_name(last.month).lower()} {last.year}"
    )


def _point_xy(
    index: int,
    count: int,
    qty: Decimal,
    *,
    y_max: float,
    pad_l: float,
    plot_w: float,
    pad_t: float,
    plot_h: float,
) -> tuple[float, float]:
    if count <= 1:
        x = pad_l + plot_w / 2
    else:
        x = pad_l + plot_w * index / (count - 1)
    y = pad_t + plot_h * (1 - float(qty) / y_max)
    return round(x, 1), round(y, 1)


def build_monthly_sales_trend(
    months: list[tuple[object, Decimal]],
    prior: list[tuple[object, Decimal]] | None = None,
) -> dict[str, object]:
    """Дві лінії: завершені місяці і ті самі місяці рік тому. Вісь X спільна."""
    width = 640
    height = 280
    pad_l, pad_r, pad_t, pad_b = 52, 16, 20, 28
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    prior_rows = prior or []
    peak = max(
        (float(qty) for _, qty in (*months, *prior_rows)),
        default=0.0,
    )
    y_max = _nice_axis_max(peak)
    count = len(months)
    baseline = pad_t + plot_h
    prior_by_index = {index: row for index, row in enumerate(prior_rows)}

    points: list[dict[str, str | float | None]] = []
    for index, (month, qty) in enumerate(months):
        start = month.start
        x, y = _point_xy(
            index,
            count,
            qty,
            y_max=y_max,
            pad_l=pad_l,
            plot_w=plot_w,
            pad_t=pad_t,
            plot_h=plot_h,
        )
        prior_row = prior_by_index.get(index)
        prior_y: float | None = None
        prior_title = ""
        if prior_row is not None:
            prior_month, prior_qty = prior_row
            _, prior_y = _point_xy(
                index,
                count,
                prior_qty,
                y_max=y_max,
                pad_l=pad_l,
                plot_w=plot_w,
                pad_t=pad_t,
                plot_h=plot_h,
            )
            prior_start = prior_month.start
            prior_title = (
                f"{uk_month_name(prior_start.month)} {prior_start.year}: "
                f"{format_qty(prior_qty)} кв. м"
            )
        points.append(
            {
                "x": x,
                "y": y,
                "label": _MONTH_SHORT[start.month - 1],
                "title": (
                    f"{uk_month_name(start.month)} {start.year}: "
                    f"{format_qty(qty)} кв. м"
                ),
                "prior_y": prior_y,
                "prior_title": prior_title,
            }
        )

    ticks: list[dict[str, str | float]] = []
    for fraction in (1.0, 0.5, 0.0):
        value = y_max * fraction
        ticks.append(
            {
                "y": round(pad_t + plot_h * (1 - fraction), 1),
                "label": _axis_qty(value),
            }
        )

    line = " ".join(f"{point['x']},{point['y']}" for point in points)
    prior_line = " ".join(
        f"{point['x']},{point['prior_y']}"
        for point in points
        if point["prior_y"] is not None
    )
    if points:
        area = (
            f"{points[0]['x']},{baseline} "
            + line
            + f" {points[-1]['x']},{baseline}"
        )
    else:
        area = ""

    period = _period_caption(months)
    prior_period = _period_caption(prior_rows)
    if prior_period:
        aria = (
            f"Загальні продажі за {period} і за аналогічний період {prior_period}"
        )
    else:
        aria = f"Загальні продажі за останні {count} завершених місяців, {period}"

    return {
        "width": width,
        "height": height,
        "baseline": baseline,
        "period": period,
        "prior_period": prior_period,
        "aria": aria,
        "line": line,
        "prior_line": prior_line,
        "area": area,
        "ticks": ticks,
        "points": points,
        "pad_l": pad_l,
    }
