from datetime import date
from decimal import Decimal

from web.analytics_periods import (
    history_period_ranges,
    month_range,
    quarter_range,
    year_range,
)
from web.services.sales_plans import PlanHistoryCell, _sum_target, _total_cell
from web.utils import plan_progress_pct


def test_plan_progress_pct_shows_overfulfillment():
    assert plan_progress_pct(Decimal("658.2"), Decimal("615")) == 107
    assert plan_progress_pct(Decimal("615"), Decimal("615")) == 100
    assert plan_progress_pct(Decimal("100"), None) == 0


def test_history_ranges_end_with_report_period():
    months = history_period_ranges("month", month_range(2026, 12), 12)
    assert months[0].label == "01.2026"
    assert months[-1].label == "12.2026"
    assert len(months) == 12

    quarters = history_period_ranges("quarter", quarter_range(2026, 4), 8)
    assert quarters[0].label == "Q1 2025"
    assert quarters[-1].label == "Q4 2026"

    years = history_period_ranges("year", year_range(2026), 5)
    assert years[0].start == date(2022, 1, 1)
    assert years[-1].label == "2026"


def test_quarter_plan_sums_monthly_targets():
    plans = {
        (3, 2026, 10): Decimal("100"),
        (3, 2026, 11): Decimal("120"),
        (3, 2026, 12): Decimal("130"),
    }
    months = [
        month_range(2026, 10),
        month_range(2026, 11),
        month_range(2026, 12),
    ]
    target, complete = _sum_target(plans, 3, months)
    assert target == Decimal("350")
    assert complete is True

    partial, partial_complete = _sum_target(plans, 3, months[:2] + [month_range(2026, 9)])
    assert partial == Decimal("220")
    assert partial_complete is False


def test_history_skips_periods_without_plan():
    empty = _total_cell(
        [
            PlanHistoryCell(actual=Decimal("10"), target=None, pct=0, plan_complete=False),
            PlanHistoryCell(actual=Decimal("20"), target=None, pct=0, plan_complete=False),
        ]
    )
    filled = _total_cell(
        [
            PlanHistoryCell(
                actual=Decimal("658.2"),
                target=Decimal("615"),
                pct=107,
                plan_complete=True,
            )
        ]
    )
    assert empty.target is None
    assert filled.target == Decimal("615")
