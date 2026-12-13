from datetime import date
from decimal import Decimal

from web.analytics_periods import completed_months_range, month_range, months_in_range
from web.compare_charts import build_monthly_sales_trend


def test_last_twelve_completed_months_skip_current():
    today = date(2026, 12, 12)
    span = completed_months_range(12, today)
    months = months_in_range(span)
    assert span.start == date(2025, 12, 1)
    assert span.end == date(2026, 12, 1)
    assert len(months) == 12
    assert months[0].start == date(2025, 12, 1)
    assert months[-1].start == date(2026, 11, 1)
    assert months[-1].label == "11.2026"
    assert all(month.start.month != 12 or month.start.year != 2026 for month in months)


def test_last_twelve_completed_months_cross_year_boundary():
    today = date(2026, 3, 15)
    months = months_in_range(completed_months_range(12, today))
    assert months[0].start == date(2025, 3, 1)
    assert months[-1].start == date(2026, 2, 1)
    assert len(months) == 12


def test_trend_chart_places_peak_and_zero():
    months = months_in_range(completed_months_range(12, date(2026, 12, 12)))
    quantities = [Decimal(0)] * 12
    quantities[2] = Decimal("100")
    chart = build_monthly_sales_trend(list(zip(months, quantities, strict=True)))
    points = chart["points"]
    assert len(points) == 12
    peak = points[2]
    zero = points[0]
    assert peak["y"] < zero["y"]
    assert zero["y"] == chart["baseline"]
    assert points[0]["x"] < points[-1]["x"]
    assert [point["label"] for point in points[:3]] == ["гру", "січ", "лют"]
    assert points[-1]["label"] == "лис"
    assert "Листопад 2026" in points[-1]["title"]
    assert "до сьогодні" not in chart["aria"]
    assert chart["period"] == "грудень 2025 — листопад 2026"


def test_trend_chart_marks_year_change():
    months = months_in_range(completed_months_range(12, date(2026, 3, 15)))
    chart = build_monthly_sales_trend(
        [(month, Decimal(0)) for month in months]
    )
    labels = [point["label"] for point in chart["points"]]
    assert labels[0] == "бер"
    assert "січ" in labels
    assert labels[-1] == "лют"
    assert chart["period"] == "березень 2025 — лютий 2026"


def test_prior_year_curve_uses_same_months_and_shared_scale():
    months = months_in_range(completed_months_range(12, date(2026, 12, 13)))
    current = [(month, Decimal("10")) for month in months]
    current[0] = (months[0], Decimal("200"))
    prior = [
        (month_range(month.start.year - 1, month.start.month), Decimal("20"))
        for month in months
    ]
    prior[3] = (prior[3][0], Decimal("400"))
    chart = build_monthly_sales_trend(current, prior)
    points = chart["points"]
    assert chart["prior_period"] == "грудень 2024 — листопад 2025"
    assert chart["period"] == "грудень 2025 — листопад 2026"
    assert "грудень 2024 — листопад 2025" in chart["aria"]
    assert points[0]["x"] == points[3]["x"] or points[0]["x"] < points[3]["x"]
    assert points[3]["prior_y"] < points[0]["y"]
    assert points[0]["prior_y"] == points[1]["prior_y"]
    assert "Грудень 2024" in points[0]["prior_title"]
    assert "Грудень 2025" in points[0]["title"]
    assert chart["prior_line"]
