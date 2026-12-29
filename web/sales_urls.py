from __future__ import annotations

from urllib.parse import urlencode

from fastapi import Request


def analytics_sales_return_url(request: Request) -> str:
    params: list[tuple[str, str]] = [("section", "sales")]
    for key in (
        "period_kind",
        "year",
        "month",
        "quarter",
        "half",
        "manager_id",
        "region_id",
        "city",
        "stand_id",
        "brand_id",
    ):
        for value in request.query_params.getlist(key):
            if value:
                params.append((key, value))
    return f"/analytics?{urlencode(params)}"
