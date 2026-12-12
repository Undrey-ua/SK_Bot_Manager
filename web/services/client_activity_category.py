"""Категорії активності торгових точок (A/B/C/X) для порівняльної аналітики."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from database.models import CompareClientCategoryRule
from web.utils import format_qty


@dataclass(frozen=True)
class ActivitySegmentCounts:
    a: int
    b: int
    c: int
    x: int

    @property
    def total(self) -> int:
        return self.a + self.b + self.c + self.x

    def pct(self, category: str) -> float:
        if self.total <= 0:
            return 0.0
        value = {"A": self.a, "B": self.b, "C": self.c, "X": self.x}[category]
        return value / self.total * 100


@dataclass(frozen=True)
class CategoryThresholdLegendItem:
    category: str
    range_text: str


def _fmt_threshold_qty(value: Decimal) -> str:
    return format_qty(value, decimals=2)


def build_category_threshold_legend(
    period_kind: str,
    rules: list[CompareClientCategoryRule],
) -> list[CategoryThresholdLegendItem]:
    """Тексти діапазонів A/B/C/X (кв. м) для легенди порівняльної аналітики."""

    by_period = rules_by_period(rules).get(period_kind, {})
    a_rule = by_period.get("A")
    b_rule = by_period.get("B")
    items: list[CategoryThresholdLegendItem] = []

    if a_rule is not None:
        a_text = f"від {_fmt_threshold_qty(a_rule.min_quantity)} кв. м"
        items.append(CategoryThresholdLegendItem("A", a_text))

    if b_rule is not None:
        if b_rule.max_quantity is not None:
            b_text = (
                f"{_fmt_threshold_qty(b_rule.min_quantity)} – "
                f"{_fmt_threshold_qty(b_rule.max_quantity)} кв. м"
            )
        else:
            b_text = f"від {_fmt_threshold_qty(b_rule.min_quantity)} кв. м"
        items.append(CategoryThresholdLegendItem("B", b_text))

    if b_rule is not None:
        c_text = (
            f"більше 0 і менше {_fmt_threshold_qty(b_rule.min_quantity)} кв. м"
        )
    elif a_rule is not None:
        c_text = f"більше 0 і менше {_fmt_threshold_qty(a_rule.min_quantity)} кв. м"
    else:
        c_text = "продажі є, але нижче порогів A і B"
    items.append(CategoryThresholdLegendItem("C", c_text))
    items.append(
        CategoryThresholdLegendItem("X", "0 кв. м продажів за звітний період")
    )
    return items


def rules_by_period(
    rules: list[CompareClientCategoryRule],
) -> dict[str, dict[str, CompareClientCategoryRule]]:
    grouped: dict[str, dict[str, CompareClientCategoryRule]] = {}
    for row in rules:
        grouped.setdefault(row.period_kind, {})[row.category] = row
    return grouped


def category_for_quantity(
    quantity: Decimal,
    period_kind: str,
    rules: list[CompareClientCategoryRule],
) -> str:
    """X — 0 кв. м; A — від порога A; B — смуга B; решта — C."""
    qty = quantity if quantity is not None else Decimal(0)
    if qty <= 0:
        return "X"
    by_period = rules_by_period(rules).get(period_kind, {})
    a_rule = by_period.get("A")
    b_rule = by_period.get("B")
    if a_rule is not None and qty >= a_rule.min_quantity:
        return "A"
    if b_rule is not None and qty >= b_rule.min_quantity:
        if b_rule.max_quantity is None or qty <= b_rule.max_quantity:
            return "B"
    return "C"


def group_client_ids_by_category(
    client_ids: list[int],
    totals_by_client: dict[int, Decimal],
    period_kind: str,
    rules: list[CompareClientCategoryRule],
) -> dict[str, list[int]]:
    """Ті самі правила, що й лічильники A/B/C/X на діаграмі."""
    grouped: dict[str, list[int]] = {"A": [], "B": [], "C": [], "X": []}
    for client_id in client_ids:
        qty = totals_by_client.get(client_id, Decimal(0))
        grouped[category_for_quantity(qty, period_kind, rules)].append(client_id)
    return grouped


def count_segments(
    client_ids: list[int],
    totals_by_client: dict[int, Decimal],
    period_kind: str,
    rules: list[CompareClientCategoryRule],
) -> ActivitySegmentCounts:
    grouped = group_client_ids_by_category(
        client_ids, totals_by_client, period_kind, rules
    )
    return ActivitySegmentCounts(
        a=len(grouped["A"]),
        b=len(grouped["B"]),
        c=len(grouped["C"]),
        x=len(grouped["X"]),
    )