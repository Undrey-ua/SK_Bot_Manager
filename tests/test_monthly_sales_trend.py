from datetime import date
from decimal import Decimal

from web.analytics_periods import months_in_range, rolling_months_range
from web.compare_charts import build_monthly_sales_trend


def test_last_twelve_months_end_on_current_month():
    today = date(2026, 12, 12)
    span = rolling_months_range(12, today)
    months = months_in_range(span)
    assert span.start == date(2026, 1, 1)
    assert span.end == date(2027, 1, 1)
    assert len(months) == 12
    assert months[0].start == date(2026, 1, 1)
    assert months[-1].start == date(2026, 12, 1)
    assert months[-1].label == "12.2026"


def test_last_twelve_months_cross_year_boundary():
    today = date(2026, 3, 15)
    months = months_in_range(rolling_months_range(12, today))
    assert [month.start for month in months][0] == date(2025, 4, 1)
    assert months[-1].start == date(2026, 3, 1)
    assert len(months) == 12


def test_trend_chart_places_peak_and_zero():
    months = months_in_range(rolling_months_range(12, date(2026, 12, 12)))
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
    assert [point["label"] for point in points[:3]] == ["січ", "лют", "бер"]
    assert "Березень 2026" in points[2]["title"]
    assert chart["period"] == "січень 2026 — грудень 2026"


def test_trend_chart_marks_year_change():
    months = months_in_range(rolling_months_range(12, date(2026, 3, 15)))
    chart = build_monthly_sales_trend(
        [(month, Decimal(0)) for month in months]
    )
    labels = [point["label"] for point in chart["points"]]
    assert labels[0] == "кві"
    assert "січ" in labels
    assert labels[-1] == "бер"
    assert chart["period"] == "квітень 2025 — березень 2026"
