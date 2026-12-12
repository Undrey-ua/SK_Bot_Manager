from decimal import Decimal

from database.models import CompareClientCategoryRule
from web.services.client_activity_category import (
    build_category_threshold_legend,
    category_for_quantity,
    count_segments,
    group_client_ids_by_category,
)


def _default_rules() -> list[CompareClientCategoryRule]:
    rows: list[CompareClientCategoryRule] = []
    for period_kind, category, min_q, max_q in (
        ("year", "A", Decimal("500"), None),
        ("year", "B", Decimal("250"), Decimal("499.99")),
        ("month", "A", Decimal("50"), Decimal("124.99")),
        ("month", "B", Decimal("2"), Decimal("49.99")),
    ):
        rows.append(
            CompareClientCategoryRule(
                period_kind=period_kind,
                category=category,
                min_quantity=min_q,
                max_quantity=max_q,
            )
        )
    return rows


def test_category_year_a_and_b():
    rules = _default_rules()
    assert category_for_quantity(Decimal("600"), "year", rules) == "A"
    assert category_for_quantity(Decimal("300"), "year", rules) == "B"
    assert category_for_quantity(Decimal("100"), "year", rules) == "C"
    assert category_for_quantity(Decimal("0"), "year", rules) == "X"


def test_category_month_bands():
    rules = _default_rules()
    assert category_for_quantity(Decimal("80"), "month", rules) == "A"
    assert category_for_quantity(Decimal("200"), "month", rules) == "A"
    assert category_for_quantity(Decimal("10"), "month", rules) == "B"
    assert category_for_quantity(Decimal("1"), "month", rules) == "C"


def test_category_quarter_high_volume_is_a_not_c():
    rules = _default_rules() + [
        CompareClientCategoryRule(
            period_kind="quarter",
            category="A",
            min_quantity=Decimal("125"),
            max_quantity=Decimal("249.99"),
        ),
        CompareClientCategoryRule(
            period_kind="quarter",
            category="B",
            min_quantity=Decimal("50"),
            max_quantity=Decimal("124.99"),
        ),
    ]
    assert category_for_quantity(Decimal("354.200"), "quarter", rules) == "A"
    assert category_for_quantity(Decimal("297.330"), "quarter", rules) == "A"
    assert category_for_quantity(Decimal("100"), "quarter", rules) == "B"


def test_category_threshold_legend_year():
    rules = _default_rules()
    items = build_category_threshold_legend("year", rules)
    assert [i.category for i in items] == ["A", "B", "C", "X"]
    assert "500" in items[0].range_text
    assert "250" in items[1].range_text and "499" in items[1].range_text
    assert "250" in items[2].range_text
    assert "0 кв. м" in items[3].range_text


def test_count_segments():
    rules = _default_rules()
    totals = {1: Decimal("60"), 2: Decimal("10"), 3: Decimal("0")}
    counts = count_segments([1, 2, 3], totals, "month", rules)
    assert counts.a == 1
    assert counts.b == 1
    assert counts.c == 0
    assert counts.x == 1


def test_category_groups_match_counts():
    rules = _default_rules()
    totals = {1: Decimal("60"), 2: Decimal("10"), 3: Decimal("1"), 4: Decimal("0")}
    grouped = group_client_ids_by_category([1, 2, 3, 4], totals, "month", rules)
    counts = count_segments([1, 2, 3, 4], totals, "month", rules)
    assert grouped == {"A": [1], "B": [2], "C": [3], "X": [4]}
    assert counts.a == len(grouped["A"])
    assert counts.b == len(grouped["B"])
    assert counts.c == len(grouped["C"])
    assert counts.x == len(grouped["X"])