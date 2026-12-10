"""Категорії активності торгових точок (A/B/C) для порівняльної аналітики."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from database.models import CompareClientCategoryRule


@dataclass(frozen=True)
class ActivitySegmentCounts:
    a: int
    b: int
    c: int

    @property
    def total(self) -> int:
        return self.a + self.b + self.c

    def pct(self, category: str) -> float:
        if self.total <= 0:
            return 0.0
        value = {"A": self.a, "B": self.b, "C": self.c}[category]
        return value / self.total * 100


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
    qty = quantity if quantity is not None else Decimal(0)
    by_period = rules_by_period(rules).get(period_kind, {})
    for letter in ("A", "B"):
        rule = by_period.get(letter)
        if rule is None:
            continue
        if qty < rule.min_quantity:
            continue
        if rule.max_quantity is not None and qty > rule.max_quantity:
            continue
        return letter
    return "C"


def count_segments(
    client_ids: list[int],
    totals_by_client: dict[int, Decimal],
    period_kind: str,
    rules: list[CompareClientCategoryRule],
) -> ActivitySegmentCounts:
    counts = {"A": 0, "B": 0, "C": 0}
    for client_id in client_ids:
        qty = totals_by_client.get(client_id, Decimal(0))
        cat = category_for_quantity(qty, period_kind, rules)
        counts[cat] += 1
    return ActivitySegmentCounts(a=counts["A"], b=counts["B"], c=counts["C"])