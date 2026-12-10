"""Дані для діаграм порівняльної аналітики."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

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
    """Два рядки (базовий / звіт) зі стеком A/B/C для порівняльної аналітики."""

    def row(title: str, counts) -> dict[str, float | str | int]:
        total = max(counts.total, 1)
        return {
            "title": title,
            "total": counts.total,
            "a": counts.a,
            "b": counts.b,
            "c": counts.c,
            "a_pct": counts.a / total * 100,
            "b_pct": counts.b / total * 100,
            "c_pct": counts.c / total * 100,
        }

    return [
        row(base_label, base),
        row(report_label, report),
    ]
