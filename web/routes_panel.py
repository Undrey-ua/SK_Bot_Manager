"""Аналітика, резерви та задачі веб-панелі."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date as date_cls
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from decimal import Decimal, InvalidOperation

from fastapi import Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.notifications.reserve_broadcast import broadcast_new_reserve
from bot.notifications.task_assign import notify_task_assigned
from config.settings import Settings
from database.models import (
    TASK_PRIORITY_LABELS,
    TASK_WORKFLOW_LABELS,
    ManagerTaskKind,
    Reserve,
    Task,
    TaskChecklistItem,
    TaskComment,
    TaskWeekNote,
    User,
    UserRole,
    normalize_manager_task_kind,
    normalize_task_priority,
    normalize_task_workflow_status,
)
from database.repositories.client import ClientRepository
from database.repositories.region import RegionRepository
from database.repositories.reserve import ReserveRepository
from database.repositories.sale import SaleRepository
from database.repositories.user import UserRepository
from web.analytics_periods import (
    halfyear_range,
    month_range,
    prev_month_range,
    quarter_range,
    year_range,
)
from database.repositories.compare_category import CompareCategoryRuleRepository
from web.compare_charts import (
    build_activity_stack_rows,
    build_compare_activity_detail_view,
    build_compare_bar_items,
    build_monthly_sales_trend,
    compare_totals_row,
    total_bar_heights,
)
from web.services.client_activity_category import build_category_threshold_legend
from web.auth import (
    assert_reserve_manage_access,
    assert_sale_manage_access,
    assert_task_manage_access,
    require_nav,
    require_reserve_create,
    require_sale_create,
    require_task_create,
)
from bot.services.catalog import CatalogService
from web.deps import query_int, query_ints, query_str, query_strs
from web.page_context import load_web_user, page_ctx, scoped_manager_filter, scoped_manager_ids
from config.team import filter_regional_managers
from web.roles import (
    can_filter_managers,
    can_filter_reserves_managers,
    can_manage_sale,
    can_manage_sales_plans,
    can_manage_tasks,
    can_pick_reserve_manager,
    resolve_reserve_form_manager_id,
    can_sale_from_reserve,
    data_owner_manager_id,
    form_owner_manager_id,
    reserve_owner_manager_id,
    reserves_scope_manager_id,
    show_reserves_manager_column,
)
from web.sales_urls import analytics_sales_return_url
from web.services.analytics import AnalyticsService
from web.services.clients_filter import (
    ClientFilters,
    SalesFilters,
    build_client_filter_options,
    build_sales_filter_options,
    sales_filters_active,
    sales_filters_to_client,
)
from web.services.dashboard import DashboardService
from web.services.sales_plans import SalesPlanProgress, SalesPlanService
from web.services.stand_transfer import StandTransferService
from web.services.tasks_board import (
    TASK_STATUS_ACTIVE,
    TASK_STATUS_COMPLETED,
    TASK_STATUS_OVERDUE,
)
from web.services.tasks_workspace import (
    UK_WEEKDAYS_SHORT,
    WORKFLOW_COLUMNS,
    _to_card,
    apply_workflow_status,
    build_task_workspace,
    filter_workspace_tasks,
    monday_of,
)
from web.sales_matrix_pdf import build_sales_matrix_pdf
from web.stands_pdf import build_stands_clients_pdf
from utils.perf import perf_span
from web.ttl_cache import get_or_load, invalidate_sales_analytics_cache
from web.utils import (
    client_stands_map_json,
    parse_manager_task_kind_filter,
    plan_progress_pct,
    tasks_page_query,
    today_kyiv,
    uk_month_name,
    warehouse_stands_map_json,
)


_STANDS_DETAIL_BUCKETS = frozenset({
    "manager_total",
    "manager_stand",
    "city_total",
    "city_stand",
    "oblast_total",
    "oblast_stand",
})

_TASK_VIEWS = frozenset({"list", "week", "calendar"})


def _normalize_task_view(raw: str | None) -> str:
    view = (raw or "").strip() or "list"
    if view == "board":
        return "week"
    if view not in _TASK_VIEWS:
        return "list"
    return view


def _parse_iso_date(raw: str | None) -> date_cls | None:
    value = (raw or "").strip()
    if not value:
        return None
    try:
        return date_cls.fromisoformat(value)
    except ValueError:
        return None


def _week_start_param(raw: str | None, *, view: str | None = None) -> str | None:
    resolved_view = _normalize_task_view(view) if view else None
    if resolved_view and resolved_view != "week":
        return None
    day = _parse_iso_date(raw)
    if day is None:
        return None
    return monday_of(day).isoformat()


def _task_return_qs(form: dict[str, str]) -> str:
    manager_id = form.get("return_manager_id", "").strip()
    view = form.get("return_view", "").strip() or None
    status = form.get("return_status", "").strip() or None
    kind = form.get("return_kind", "").strip() or None
    task_id = form.get("return_task", "").strip()
    return tasks_page_query(
        manager_id=int(manager_id) if manager_id.isdigit() else None,
        status=status,
        kind=kind,
        view=_normalize_task_view(view) if view else None,
        task=int(task_id) if task_id.isdigit() else None,
        week_start=_week_start_param(form.get("return_week_start"), view=view),
        show_completed=form.get("return_show_completed", "").strip()
        in ("1", "true", "yes", "on"),
    )


async def _load_stands_clients_detail(request, user, service: AnalyticsService):
    bucket = (query_str(request, "bucket") or "").strip()
    if bucket not in _STANDS_DETAIL_BUCKETS:
        raise HTTPException(status_code=400, detail="Invalid bucket")
    manager_ids = scoped_manager_ids(user, query_ints(request, "manager_id"))
    filters = ClientFilters(
        manager_ids=manager_ids,
        region_ids=query_ints(request, "region_id"),
        cities=query_strs(request, "city"),
        stand_ids=query_ints(request, "stand_id"),
    )
    city_detail = query_str(request, "city_detail") or None
    detail_kwargs = {
        "manager": query_str(request, "manager") or None,
        "stand": query_str(request, "stand") or None,
        "city": city_detail,
        "oblast": query_str(request, "oblast") or None,
    }
    rows = await service.stands_clients_detail(filters, bucket=bucket, **detail_kwargs)
    title = service.stands_detail_title(bucket, **detail_kwargs)
    return rows, title


@dataclass(frozen=True)
class _ComparePeriods:
    compare_kind: str
    a_year: int
    a_month: int
    a_quarter: int
    a_half: int
    b_year: int
    b_month: int
    b_quarter: int
    b_half: int
    report_range: object
    base_range: object


def _resolve_compare_periods(
    request: Request,
    *,
    today: date_cls,
    default_quarter: int,
) -> _ComparePeriods:
    """Ті самі періоди, що на сторінці порівняння. Список категорії має збігатися з діаграмою."""
    compare_kind = query_str(request, "compare_kind", default="month") or "month"
    prev_period = prev_month_range(today.year, today.month)
    default_b_quarter = (prev_period.start.month - 1) // 3 + 1

    a_year = query_int(request, "a_year", default=today.year) or today.year
    a_month = query_int(request, "a_month", default=today.month) or today.month
    a_quarter = query_int(request, "a_quarter", default=default_quarter) or default_quarter
    b_year = (
        query_int(request, "b_year", default=prev_period.start.year)
        or prev_period.start.year
    )
    b_month = (
        query_int(request, "b_month", default=prev_period.start.month)
        or prev_period.start.month
    )
    b_quarter = (
        query_int(request, "b_quarter", default=default_b_quarter)
        or default_b_quarter
    )
    default_a_half = 1 if today.month <= 6 else 2
    if default_a_half == 1:
        default_b_half = 2
        default_b_year_for_half = today.year - 1
    else:
        default_b_half = 1
        default_b_year_for_half = today.year
    a_half = query_int(request, "a_half", default=default_a_half) or default_a_half
    b_half = query_int(request, "b_half", default=default_b_half) or default_b_half

    if compare_kind == "year":
        default_b_year = today.year - 1
        a_year = query_int(request, "a_year", default=today.year) or today.year
        b_year = query_int(request, "b_year", default=default_b_year) or default_b_year
        report_range = year_range(a_year)
        base_range = year_range(b_year)
    elif compare_kind == "quarter":
        report_range = quarter_range(a_year, a_quarter)
        base_range = quarter_range(b_year, b_quarter)
    elif compare_kind == "halfyear":
        a_year = query_int(request, "a_year", default=today.year) or today.year
        b_year = (
            query_int(request, "b_year", default=default_b_year_for_half)
            or default_b_year_for_half
        )
        report_range = halfyear_range(a_year, a_half)
        base_range = halfyear_range(b_year, b_half)
    else:
        report_range = month_range(a_year, a_month)
        base_range = month_range(b_year, b_month)

    return _ComparePeriods(
        compare_kind=compare_kind,
        a_year=a_year,
        a_month=a_month,
        a_quarter=a_quarter,
        a_half=a_half,
        b_year=b_year,
        b_month=b_month,
        b_quarter=b_quarter,
        b_half=b_half,
        report_range=report_range,
        base_range=base_range,
    )


def _resolve_sales_period(
    period_kind: str,
    year: int,
    month: int,
    quarter: int,
    half: int = 1,
):
    if period_kind == "halfyear":
        return halfyear_range(year, half)
    if period_kind == "quarter":
        return quarter_range(year, quarter)
    if period_kind == "year":
        return year_range(year)
    return month_range(year, month)


def _sales_analytics_cache_key(
    *,
    period_kind: str,
    year: int,
    month: int,
    quarter: int,
    half: int,
    sales_filters: SalesFilters,
    include_plans: bool,
) -> str:
    """Ключ без двокрапки всередині значень: місто на кшталт «a:b» не змішує фільтри.

    manager_id уже звужений правами користувача. include_plans відрізняє звіт
    керівника (з планами) від звіту менеджера з тими самими фільтрами.
    """
    filters = sales_filters

    def flag(value: bool | None) -> str:
        if value is None:
            return ""
        return "1" if value else "0"

    parts = [
        period_kind,
        str(year),
        str(month),
        str(quarter),
        str(half),
        ",".join(str(item) for item in filters.manager_ids),
        ",".join(str(item) for item in filters.region_ids),
        ",".join(filters.cities),
        ",".join(str(item) for item in filters.stand_ids),
        ",".join(str(item) for item in filters.brand_ids),
        flag(filters.is_potential),
        flag(filters.is_pvc),
        "1" if include_plans else "0",
    ]
    return "sales-bundle:" + "\x1f".join(parts)


def _plan_total(rows: list[SalesPlanProgress]) -> SalesPlanProgress | None:
    if not rows:
        return None
    actual = sum((row.actual for row in rows), Decimal(0))
    targets = [row.target for row in rows if row.target is not None]
    target = sum(targets, Decimal(0)) if targets else None
    return SalesPlanProgress(
        manager_id=0,
        manager_name="Разом",
        target=target,
        actual=actual,
        pct=plan_progress_pct(actual, target),
        plan_complete=all(row.target is not None and row.plan_complete for row in rows),
    )


def _with_plan_progress(
    items: list[dict],
    base_rows: list[SalesPlanProgress],
    report_rows: list[SalesPlanProgress],
) -> list[dict]:
    base_by_name = {row.manager_name: row for row in base_rows}
    report_by_name = {row.manager_name: row for row in report_rows}
    enriched: list[dict] = []
    for item in items:
        row = dict(item)
        base_plan = base_by_name.get(str(item["label"]))
        report_plan = report_by_name.get(str(item["label"]))
        row["base_plan_pct"] = (
            base_plan.pct if base_plan and base_plan.target and base_plan.plan_complete else None
        )
        row["report_plan_pct"] = (
            report_plan.pct
            if report_plan and report_plan.target and report_plan.plan_complete
            else None
        )
        row["base_plan_incomplete"] = bool(
            base_plan and base_plan.target and not base_plan.plan_complete
        )
        row["report_plan_incomplete"] = bool(
            report_plan and report_plan.target and not report_plan.plan_complete
        )
        enriched.append(row)
    return enriched


async def _load_sales_analytics_bundle(
    service: AnalyticsService,
    plan_service: SalesPlanService,
    *,
    period,
    sales_filters: SalesFilters,
    period_kind: str,
    year: int,
    month: int,
    quarter: int,
    half: int,
    include_plans: bool,
):
    cache_key = _sales_analytics_cache_key(
        period_kind=period_kind,
        year=year,
        month=month,
        quarter=quarter,
        half=half,
        sales_filters=sales_filters,
        include_plans=include_plans,
    )

    async def loader():
        async with perf_span("analytics.sales_bundle.compute"):
            # Послідовно: одна AsyncSession не терпить паралельних запитів.
            return {
                "sales_by_manager": await service.sales_by_manager(period, sales_filters),
                "sales_by_brand": await service.sales_by_brand(period, sales_filters),
                "sales_by_client": await service.sales_by_client(period, sales_filters),
                "sales_by_oblast": await service.sales_by_oblast(period, sales_filters),
                "brands_by_city_rows": await service.brands_by_city_split(
                    period, sales_filters
                ),
                "brands_by_oblast_rows": await service.brands_by_oblast_split(
                    period, sales_filters
                ),
                "total_sales": await service.sales_total(period, sales_filters),
                "sales_ledger": await service.sales_ledger(period, sales_filters),
                "sales_plan_progress": (
                    await plan_service.progress_for_range(
                        month_range(year, month),
                        manager_ids=sales_filters.manager_ids,
                    )
                    if include_plans
                    else []
                ),
            }

    async with perf_span("analytics.sales_bundle"):
        return await get_or_load(cache_key, loader)


def _analytics_partial_query(request: Request) -> str:
    return str(request.url.query)


def _analytics_sales_filters(request: Request, user) -> SalesFilters:
    return SalesFilters(
        manager_ids=scoped_manager_ids(user, query_ints(request, "manager_id")),
        region_ids=query_ints(request, "region_id"),
        cities=query_strs(request, "city"),
        stand_ids=query_ints(request, "stand_id"),
        brand_ids=query_ints(request, "brand_id"),
    )


def _analytics_client_filters(request: Request, user) -> ClientFilters:
    return ClientFilters(
        manager_ids=scoped_manager_ids(user, query_ints(request, "manager_id")),
        region_ids=query_ints(request, "region_id"),
        cities=query_strs(request, "city"),
        stand_ids=query_ints(request, "stand_id"),
    )


def _clients_for_manager_ids(clients, manager_ids: tuple[int, ...]):
    if not manager_ids:
        return clients
    selected = set(manager_ids)
    return [client for client in clients if client.manager_id in selected]


def _optional_form_int(value: str | None) -> int | None:
    text = (value or "").strip()
    if not text:
        return None
    if not text.isdigit():
        raise HTTPException(status_code=400, detail="Невірний артикул")
    return int(text)


async def _resolve_catalog_choice(
    session: AsyncSession,
    *,
    brand_id: int,
    article_id: int | None,
):
    try:
        return await CatalogService(session).resolve_sale_choice(
            collection_id=None,
            brand_id=brand_id,
            article_id=article_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def register_panel_routes(
    app,
    *,
    templates,
    get_session,
    require_auth,
    dashboard_service,
    settings: Settings,
):
    def analytics_service(session: AsyncSession = Depends(get_session)) -> AnalyticsService:
        return AnalyticsService(session)

    def sales_plan_service(session: AsyncSession = Depends(get_session)) -> SalesPlanService:
        return SalesPlanService(session)

    @app.get("/analytics", response_class=HTMLResponse)
    async def analytics_page(
        request: Request,
        session: AsyncSession = Depends(get_session),
        service: AnalyticsService = Depends(analytics_service),
        dashboard: DashboardService = Depends(dashboard_service),
        plan_service: SalesPlanService = Depends(sales_plan_service),
        _auth: Response | None = Depends(require_auth),
        section: str = "sales",
        period_kind: str = "month",
        year: int | None = None,
        month: int | None = None,
        quarter: int | None = None,
        half: int | None = None,
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        require_nav(user, "analytics")
        manager_ids = scoped_manager_ids(user, query_ints(request, "manager_id"))

        today = date_cls.today()
        year = year or today.year
        month = month or today.month
        quarter = quarter or ((month - 1) // 3 + 1)
        half = half or (1 if month <= 6 else 2)

        managers = await service.list_managers()
        ctx = page_ctx(
            user,
            active_nav="analytics",
            section=section,
            analytics_section=section,
            managers=managers,
            selected_manager_ids=manager_ids,
        )

        if section == "sales":
            sales_filters = _analytics_sales_filters(request, user)
            filter_clients_pool = _clients_for_manager_ids(
                await dashboard.list_clients_for_filters(
                    manager_id=manager_ids[0] if len(manager_ids) == 1 else None,
                ),
                manager_ids,
            )
            stands = await dashboard.list_active_stands()
            brands = await dashboard.list_all_brands()
            filter_opts = build_sales_filter_options(
                filter_clients_pool,
                stands,
                brands,
                manager_ids=sales_filters.manager_ids,
                region_ids=sales_filters.region_ids,
            )
            period = _resolve_sales_period(period_kind, year, month, quarter, half)
            bundle = await _load_sales_analytics_bundle(
                service,
                plan_service,
                period=period,
                sales_filters=sales_filters,
                period_kind=period_kind,
                year=year,
                month=month,
                quarter=quarter,
                half=half,
                include_plans=period_kind == "month" and can_filter_managers(user),
            )
            partial_q = _analytics_partial_query(request)

            ctx.update(
                period_kind=period_kind,
                year=year,
                month=month,
                quarter=quarter,
                half=half,
                period_label=period.label,
                period_kind_label={
                    "month": "місяць",
                    "quarter": "квартал",
                    "halfyear": "півріччя",
                    "year": "рік",
                }.get(period_kind, period_kind),
                sales_by_manager=bundle["sales_by_manager"],
                sales_by_brand=bundle["sales_by_brand"],
                sales_by_client=bundle["sales_by_client"],
                sales_by_oblast=bundle["sales_by_oblast"],
                brands_by_city_rows=bundle["brands_by_city_rows"],
                brands_by_oblast_rows=bundle["brands_by_oblast_rows"],
                total_sales=bundle["total_sales"],
                sales_ledger=bundle["sales_ledger"],
                sales_plan_progress=bundle["sales_plan_progress"],
                sales_plan_total=_plan_total(bundle["sales_plan_progress"]),
                filter_regions=filter_opts.regions,
                filter_cities=filter_opts.cities,
                filter_stands=filter_opts.stands,
                filter_brands=filter_opts.brands,
                selected_region_ids=sales_filters.region_ids,
                selected_cities=sales_filters.cities,
                selected_stand_ids=sales_filters.stand_ids,
                selected_brand_ids=sales_filters.brand_ids,
                sales_has_filters=sales_filters_active(sales_filters),
                sales_matrix_partial_url=f"/analytics/partials/sales-matrix?{partial_q}",
                sales_matrix_pdf_url=f"/analytics/sales-matrix.pdf?{partial_q}",
                inactive_stands_partial_url=f"/analytics/partials/inactive-stands?{partial_q}",
                sales_return_url=analytics_sales_return_url(request),
                can_manage_sale=can_manage_sale,
                sale_default_sold_at=period.start.isoformat(),
                sales_plan_month_label=uk_month_name(month),
            )
            return templates.TemplateResponse(request, "analytics.html", ctx)

        if section == "articles":
            period = _resolve_sales_period(period_kind, year, month, quarter, half)
            selected_stand_ids = query_ints(request, "stand_id")
            selected_client_ids = query_ints(request, "client_id")
            stands = await dashboard.list_active_stands()
            clients = _clients_for_manager_ids(
                await dashboard.list_clients_for_filters(
                    manager_id=manager_ids[0] if len(manager_ids) == 1 else None,
                ),
                manager_ids,
            )
            clients.sort(key=lambda c: c.name.casefold())
            rows = await service.sales_by_article(
                period,
                manager_ids=manager_ids or None,
                stand_ids=list(selected_stand_ids) or None,
                client_ids=selected_client_ids or None,
            )
            total_sales = sum((row.quantity for row in rows), Decimal(0))
            ctx.update(
                period_kind=period_kind,
                year=year,
                month=month,
                quarter=quarter,
                half=half,
                period_label=period.label,
                filter_stands=[(s.id, s.name) for s in stands],
                filter_clients=[(c.id, c.name) for c in clients],
                selected_stand_ids=selected_stand_ids,
                selected_client_ids=selected_client_ids,
                article_sales_rows=rows,
                total_sales=total_sales,
                sales_has_filters=bool(
                    manager_ids and can_filter_managers(user)
                    or selected_stand_ids
                    or selected_client_ids
                ),
            )
            return templates.TemplateResponse(request, "analytics.html", ctx)

        if section == "compare":
            periods = _resolve_compare_periods(
                request, today=today, default_quarter=quarter
            )
            compare_kind = periods.compare_kind
            a_year = periods.a_year
            a_month = periods.a_month
            a_quarter = periods.a_quarter
            a_half = periods.a_half
            b_year = periods.b_year
            b_month = periods.b_month
            b_quarter = periods.b_quarter
            b_half = periods.b_half
            report_range = periods.report_range
            base_range = periods.base_range
            sales_filters = _analytics_sales_filters(request, user)

            async with perf_span("analytics.compare"):
                all_clients = await service.list_non_pvc_clients()
                stands = await dashboard.list_active_stands()
                brands = await dashboard.list_all_brands()
                filter_opts = build_sales_filter_options(
                    all_clients,
                    stands,
                    brands,
                    manager_ids=sales_filters.manager_ids,
                    region_ids=sales_filters.region_ids,
                )

                compare_managers = await service.compare_managers_table(
                    report_range, base_range, sales_filters
                )
                compare_kpis = await service.compare_kpis(
                    report_range, base_range, sales_filters
                )
                compare_activity_detail = await service.compare_activity_detail(
                    report_range, base_range, sales_filters
                )
                compare_brands = await service.compare_brands(
                    report_range, base_range, sales_filters
                )
                category_rules = await CompareCategoryRuleRepository(session).list_all()
                compare_clients = await service.compare_clients(
                    report_range,
                    base_range,
                    sales_filters,
                    period_kind=compare_kind,
                    category_rules=category_rules,
                )
                activity_report, activity_base = await service.compare_client_activity(
                    report_range,
                    base_range,
                    sales_filters,
                    period_kind=compare_kind,
                    category_rules=category_rules,
                )
                compare_total = compare_totals_row(compare_managers)
                compare_total_base_pct, compare_total_report_pct = (
                    total_bar_heights(compare_total.previous, compare_total.current)
                    if compare_total
                    else (0.0, 0.0)
                )
                current_months, prior_months = await service.monthly_sales_with_prior_year(
                    today, sales_filters
                )
                compare_sales_trend = build_monthly_sales_trend(
                    current_months, prior_months
                )
                compare_plan_report = []
                compare_plan_base = []
                compare_plan_history = None
                if can_filter_managers(user):
                    compare_plan_report = await plan_service.progress_for_range(
                        report_range,
                        manager_ids=sales_filters.manager_ids,
                    )
                    compare_plan_base = await plan_service.progress_for_range(
                        base_range,
                        manager_ids=sales_filters.manager_ids,
                    )
                    compare_plan_history = await plan_service.history_for_kind(
                        compare_kind,
                        report_range,
                        manager_ids=sales_filters.manager_ids,
                    )

            ctx.update(
                compare_kind=compare_kind,
                a_year=a_year,
                a_month=a_month,
                a_quarter=a_quarter,
                a_half=a_half,
                b_year=b_year,
                b_month=b_month,
                b_quarter=b_quarter,
                b_half=b_half,
                report_label=report_range.label,
                base_label=base_range.label,
                compare_managers=compare_managers,
                compare_kpis=compare_kpis,
                compare_brands=compare_brands,
                compare_clients=compare_clients,
                compare_total=compare_total,
                compare_total_base_pct=compare_total_base_pct,
                compare_total_report_pct=compare_total_report_pct,
                compare_sales_trend=compare_sales_trend,
                compare_brand_bars=build_compare_bar_items(compare_brands),
                compare_manager_bars=_with_plan_progress(
                    build_compare_bar_items(compare_managers),
                    compare_plan_base,
                    compare_plan_report,
                ),
                compare_plan_report=compare_plan_report,
                compare_plan_base=compare_plan_base,
                compare_plan_report_by_name={
                    row.manager_name: row for row in compare_plan_report
                },
                compare_plan_base_by_name={
                    row.manager_name: row for row in compare_plan_base
                },
                compare_plan_report_total=_plan_total(compare_plan_report),
                compare_plan_base_total=_plan_total(compare_plan_base),
                compare_plan_history=compare_plan_history,
                compare_activity_detail=build_compare_activity_detail_view(
                    compare_activity_detail
                ),
                compare_activity_bars=build_activity_stack_rows(
                    activity_base,
                    activity_report,
                    base_label=base_range.label,
                    report_label=report_range.label,
                ),
                compare_category_legend=build_category_threshold_legend(
                    compare_kind, category_rules
                ),
                filter_regions=filter_opts.regions,
                filter_cities=filter_opts.cities,
                filter_stands=filter_opts.stands,
                filter_brands=filter_opts.brands,
                selected_region_ids=sales_filters.region_ids,
                selected_cities=sales_filters.cities,
                selected_stand_ids=sales_filters.stand_ids,
                selected_brand_ids=sales_filters.brand_ids,
                sales_has_filters=sales_filters_active(sales_filters),
                compare_plan_slice_filters=bool(
                    sales_filters.region_ids
                    or sales_filters.cities
                    or sales_filters.stand_ids
                    or sales_filters.brand_ids
                ),
            )
            return templates.TemplateResponse(request, "analytics_compare.html", ctx)

        if section == "stands":
            filters = _analytics_client_filters(request, user)
            async with perf_span("analytics.stands"):
                all_clients = await service.list_non_pvc_clients()
                stands = await dashboard.list_active_stands()
                opts = build_client_filter_options(
                    all_clients,
                    stands,
                    manager_ids=filters.manager_ids,
                    region_ids=filters.region_ids,
                )
                owner = data_owner_manager_id(user) or user.id
                if can_filter_managers(user) and not filters.manager_ids:
                    move_clients = all_clients
                elif filters.manager_ids:
                    move_clients = [
                        c for c in all_clients if c.manager_id in filters.manager_ids
                    ]
                else:
                    move_clients = [c for c in all_clients if c.manager_id == owner]

                scope_name = "всі"
                if len(filters.manager_ids) == 1:
                    picked = next(
                        (m for m in managers if m.id == filters.manager_ids[0]),
                        None,
                    )
                    if picked is not None:
                        scope_name = picked.name.split()[0]
                elif len(filters.manager_ids) > 1:
                    scope_name = "кілька менеджерів"
                elif not can_filter_managers(user):
                    scope_name = user.name.split()[0]

                wh_owner = (
                    filters.manager_ids[0] if len(filters.manager_ids) == 1 else owner
                )
                wh_svc = StandTransferService(session)
                wh_stock = await wh_svc.list_warehouse_stock(wh_owner)
                stands_total_by_manager = await service.stands_total_by_manager(filters)
                stands_by_manager_stand = await service.stands_by_manager_and_stand(
                    filters
                )
                stands_totals_city = await service.stands_totals_by_city(filters)
                stands_by_city = await service.stands_by_city_and_stand(filters)
                stands_totals_oblast = await service.stands_totals_by_oblast(filters)
                stands_by_oblast = await service.stands_by_oblast_and_stand(filters)

            ctx.update(
                stands_scope_name=scope_name,
                warehouse_manager_id=wh_owner,
                warehouse_stands_json=warehouse_stands_map_json(wh_stock),
                stands_total_by_manager=stands_total_by_manager,
                stands_by_manager_stand=stands_by_manager_stand,
                stands_totals_city=stands_totals_city,
                stands_by_city=stands_by_city,
                stands_totals_oblast=stands_totals_oblast,
                stands_by_oblast=stands_by_oblast,
                filter_regions=opts.regions,
                filter_cities=opts.cities,
                filter_stands=opts.stands,
                selected_region_ids=filters.region_ids,
                selected_cities=filters.cities,
                selected_stand_ids=filters.stand_ids,
                stands_has_filters=any(
                    [
                        filters.manager_ids and can_filter_managers(user),
                        filters.region_ids,
                        filters.cities,
                        filters.stand_ids,
                    ]
                ),
                move_clients=move_clients,
                client_stands_json=client_stands_map_json(move_clients),
            )
            return templates.TemplateResponse(request, "analytics.html", ctx)

        return RedirectResponse("/analytics?section=sales", status_code=303)

    @app.get("/analytics/partials/sales-matrix", response_class=HTMLResponse)
    async def analytics_sales_matrix_partial(
        request: Request,
        session: AsyncSession = Depends(get_session),
        service: AnalyticsService = Depends(analytics_service),
        _auth: Response | None = Depends(require_auth),
        period_kind: str = "month",
        year: int | None = None,
        month: int | None = None,
        quarter: int | None = None,
        half: int | None = None,
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        require_nav(user, "analytics")
        today = date_cls.today()
        year = year or today.year
        month = month or today.month
        quarter = quarter or ((month - 1) // 3 + 1)
        half = half or (1 if month <= 6 else 2)
        sales_filters = _analytics_sales_filters(request, user)
        period = _resolve_sales_period(period_kind, year, month, quarter, half)
        sales_matrix_cols, sales_matrix_rows = await service.sales_matrix_from_stands(
            period, sales_filters
        )
        return templates.TemplateResponse(
            request,
            "partials/sales_matrix_block.html",
            {
                "period_label": period.label,
                "sales_matrix_cols": sales_matrix_cols,
                "sales_matrix_rows": sales_matrix_rows,
                "sales_matrix_pdf_url": f"/analytics/sales-matrix.pdf?{request.url.query}",
            },
        )

    @app.get("/analytics/sales-matrix.pdf")
    async def analytics_sales_matrix_pdf(
        request: Request,
        session: AsyncSession = Depends(get_session),
        service: AnalyticsService = Depends(analytics_service),
        _auth: Response | None = Depends(require_auth),
    ) -> Response:
        user = await load_web_user(request, session)
        require_nav(user, "analytics")
        today = date_cls.today()
        year = query_int(request, "year", default=today.year) or today.year
        month = query_int(request, "month", default=today.month) or today.month
        quarter = query_int(request, "quarter") or ((month - 1) // 3 + 1)
        half = query_int(request, "half") or (1 if month <= 6 else 2)
        period_kind = query_str(request, "period_kind", default="month") or "month"
        sales_filters = _analytics_sales_filters(request, user)
        period = _resolve_sales_period(period_kind, year, month, quarter, half)
        sales_matrix_cols, sales_matrix_rows = await service.sales_matrix_from_stands(
            period, sales_filters
        )
        title = f"Продажі (матриця) — {period.label}"
        try:
            pdf_bytes = build_sales_matrix_pdf(
                title=title,
                columns=sales_matrix_cols,
                rows=sales_matrix_rows,
                generated_at=datetime.now(ZoneInfo("Europe/Kyiv")),
            )
        except FileNotFoundError as e:
            raise HTTPException(status_code=500, detail=str(e)) from e
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": 'attachment; filename="sales-matrix.pdf"'
            },
        )

    @app.get("/analytics/partials/inactive-stands", response_class=HTMLResponse)
    async def analytics_inactive_stands_partial(
        request: Request,
        session: AsyncSession = Depends(get_session),
        service: AnalyticsService = Depends(analytics_service),
        _auth: Response | None = Depends(require_auth),
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        require_nav(user, "analytics")
        sales_filters = _analytics_sales_filters(request, user)
        inactive_filters = sales_filters_to_client(sales_filters)
        inactive_3, inactive_6 = await service.stands_not_worked(inactive_filters)
        stands_not_worked_rows = sorted(
            [*inactive_3, *inactive_6],
            key=lambda r: (
                r.period_label,
                r.stand_name.casefold(),
                r.client_label.casefold(),
            ),
        )
        return templates.TemplateResponse(
            request,
            "partials/inactive_stands_block.html",
            page_ctx(
                user,
                stands_not_worked_rows=stands_not_worked_rows,
                stands_not_worked_count_3=len(inactive_3),
                stands_not_worked_count_6=len(inactive_6),
            ),
        )

    @app.get("/analytics/partials/compare-category-clients", response_class=HTMLResponse)
    async def analytics_compare_category_clients(
        request: Request,
        session: AsyncSession = Depends(get_session),
        service: AnalyticsService = Depends(analytics_service),
        _auth: Response | None = Depends(require_auth),
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        require_nav(user, "analytics")
        category = (query_str(request, "category") or "").strip().upper()
        side = (query_str(request, "side") or "").strip()
        if category not in {"A", "B", "C", "X"} or side not in {"base", "report"}:
            raise HTTPException(status_code=400, detail="Invalid category")
        today = date_cls.today()
        month = query_int(request, "month", default=today.month) or today.month
        default_quarter = query_int(request, "quarter") or ((month - 1) // 3 + 1)
        periods = _resolve_compare_periods(
            request, today=today, default_quarter=default_quarter
        )
        sales_filters = _analytics_sales_filters(request, user)
        date_range = periods.report_range if side == "report" else periods.base_range
        category_rules = await CompareCategoryRuleRepository(session).list_all()
        rows = await service.compare_category_clients(
            date_range,
            sales_filters,
            period_kind=periods.compare_kind,
            category=category,
            category_rules=category_rules,
        )
        return templates.TemplateResponse(
            request,
            "partials/compare_category_clients.html",
            page_ctx(
                user,
                rows=rows,
                category=category,
                period_label=date_range.label,
            ),
        )

    @app.get("/analytics/partials/stands-clients", response_class=HTMLResponse)
    async def analytics_stands_clients_partial(
        request: Request,
        session: AsyncSession = Depends(get_session),
        service: AnalyticsService = Depends(analytics_service),
        _auth: Response | None = Depends(require_auth),
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        require_nav(user, "analytics")
        rows, title = await _load_stands_clients_detail(request, user, service)
        return templates.TemplateResponse(
            request,
            "partials/stands_clients_detail.html",
            page_ctx(
                user,
                rows=rows,
                detail_title=title,
            ),
        )

    @app.get("/analytics/stands-clients.pdf")
    async def analytics_stands_clients_pdf(
        request: Request,
        session: AsyncSession = Depends(get_session),
        service: AnalyticsService = Depends(analytics_service),
        _auth: Response | None = Depends(require_auth),
    ) -> Response:
        user = await load_web_user(request, session)
        require_nav(user, "analytics")
        rows, title = await _load_stands_clients_detail(request, user, service)
        try:
            pdf_bytes = build_stands_clients_pdf(
                title=title,
                rows=rows,
                show_manager=can_filter_managers(user),
                generated_at=datetime.now(ZoneInfo("Europe/Kyiv")),
            )
        except FileNotFoundError as e:
            raise HTTPException(status_code=500, detail=str(e)) from e
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": 'attachment; filename="stands-clients.pdf"'
            },
        )

    @app.get("/sales/{sale_id}/edit", response_class=HTMLResponse)
    async def sale_edit_page(
        request: Request,
        sale_id: int,
        session: AsyncSession = Depends(get_session),
        dashboard: DashboardService = Depends(dashboard_service),
        _auth: Response | None = Depends(require_auth),
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        require_nav(user, "analytics")
        await assert_sale_manage_access(session, user, sale_id)
        sale = await SaleRepository(session).get_by_id(sale_id)
        if sale is None:
            raise HTTPException(status_code=404, detail="Продаж не знайдено")
        clients = [
            c
            for c in await dashboard.list_clients()
            if c.manager_id == sale.manager_id
        ]
        clients.sort(key=lambda c: c.name.casefold())
        from bot.utils.client_brands import brands_for_client

        active_brands = await dashboard.list_active_brands()
        client = await dashboard.get_client(sale.client_id)
        brands = brands_for_client(client, active_brands) if client is not None else list(active_brands)
        if sale.brand is not None and sale.brand.id not in {b.id for b in brands}:
            brands.append(sale.brand)
        brands.sort(key=lambda b: (b.sort_order, b.name))
        catalog = CatalogService(session)
        collection = await catalog.get_collection_by_brand(sale.brand_id)
        articles = []
        if collection is not None:
            articles = [
                row for row in collection.articles if row.is_active or row.id == sale.article_id
            ]
        return_url = request.query_params.get("return_url") or "/analytics?section=sales"
        return templates.TemplateResponse(
            request,
            "sale_form.html",
            page_ctx(
                user,
                active_nav="analytics",
                analytics_section="sales",
                sale=sale,
                clients=clients,
                brands=brands,
                articles=articles,
                return_url=return_url,
            ),
        )

    @app.post("/sales/{sale_id}/edit")
    async def sale_edit_save(
        request: Request,
        sale_id: int,
        session: AsyncSession = Depends(get_session),
        dashboard: DashboardService = Depends(dashboard_service),
        _auth: Response | None = Depends(require_auth),
        client_id: int = Form(...),
        brand_id: int = Form(...),
        article_id: str = Form(""),
        quantity: str = Form(...),
        sold_at: str = Form(...),
        comment: str = Form(""),
        return_url: str = Form("/analytics?section=sales"),
    ) -> RedirectResponse:
        user = await load_web_user(request, session)
        require_nav(user, "analytics")
        manager_id = await assert_sale_manage_access(session, user, sale_id)
        sale = await SaleRepository(session).get_by_id(sale_id)
        if sale is None:
            raise HTTPException(status_code=404, detail="Продаж не знайдено")

        client = await dashboard.get_client(client_id)
        if client is None or client.manager_id != manager_id:
            raise HTTPException(status_code=400, detail="Невірна торгова точка")

        from bot.utils.client_brands import brands_for_client, sale_is_from_swatch

        all_brands = await dashboard.list_active_brands()
        allowed_ids = {b.id for b in brands_for_client(client, all_brands)}
        same_sale = brand_id == sale.brand_id and client_id == sale.client_id
        if brand_id not in allowed_ids and not same_sale:
            raise HTTPException(status_code=400, detail="Невірна колекція")
        parsed_article_id = _optional_form_int(article_id)
        _brand, _collection, article = await _resolve_catalog_choice(
            session, brand_id=brand_id, article_id=parsed_article_id
        )
        if same_sale:
            from_swatch = sale.from_swatch
        else:
            from_swatch = sale_is_from_swatch(client, brand_id, all_brands)

        try:
            qty = Decimal(quantity.replace(",", ".").strip())
        except InvalidOperation as exc:
            raise HTTPException(status_code=400, detail="Невірна кількість") from exc
        if qty <= 0:
            raise HTTPException(status_code=400, detail="Кількість має бути більше 0")

        try:
            sale_date = date_cls.fromisoformat(sold_at.strip())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Невірна дата продажу") from exc

        await SaleRepository(session).update(
            sale_id,
            client_id=client_id,
            brand_id=brand_id,
            quantity=qty,
            sold_at=sale_date,
            comment=comment.strip() or None,
            from_swatch=from_swatch,
            article_id=article.id if article is not None else None,
            update_article=True,
        )
        await session.commit()
        invalidate_sales_analytics_cache()
        safe_return = return_url if return_url.startswith("/analytics") else "/analytics?section=sales"
        return RedirectResponse(safe_return, status_code=303)

    @app.post("/sales/{sale_id}/delete")
    async def sale_delete(
        request: Request,
        sale_id: int,
        session: AsyncSession = Depends(get_session),
        _auth: Response | None = Depends(require_auth),
        return_url: str = Form("/analytics?section=sales"),
    ) -> RedirectResponse:
        user = await load_web_user(request, session)
        require_nav(user, "analytics")
        await assert_sale_manage_access(session, user, sale_id)
        deleted = await SaleRepository(session).delete(sale_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Продаж не знайдено")
        await session.commit()
        invalidate_sales_analytics_cache()
        safe_return = return_url if return_url.startswith("/analytics") else "/analytics?section=sales"
        return RedirectResponse(safe_return, status_code=303)

    @app.post("/sales/new")
    async def sale_create(
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth: Response | None = Depends(require_auth),
        client_id: int = Form(...),
        brand_id: int = Form(...),
        article_id: str = Form(""),
        quantity: str = Form(...),
        sold_at: str = Form(...),
        comment: str = Form(""),
        manager_id: str = Form(""),
        return_url: str = Form("/analytics?section=sales"),
    ) -> RedirectResponse:
        user = await load_web_user(request, session)
        require_nav(user, "analytics")
        require_sale_create(user)

        requested_manager_id = (
            int(manager_id.strip())
            if can_pick_reserve_manager(user) and manager_id.strip().isdigit()
            else None
        )
        if can_pick_reserve_manager(user) and requested_manager_id is None:
            raise HTTPException(status_code=400, detail="Оберіть менеджера")
        try:
            target_manager_id = resolve_reserve_form_manager_id(
                user, requested_manager_id
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Оберіть менеджера") from exc

        client = await ClientRepository(session).get_by_id(client_id)
        if client is None or client.manager_id != target_manager_id:
            raise HTTPException(status_code=400, detail="Невірна торгова точка")

        from bot.utils.client_brands import brands_for_client, sale_is_from_swatch
        from database.repositories.brand import BrandRepository

        all_brands = await BrandRepository(session).list_active()
        allowed_ids = {b.id for b in brands_for_client(client, all_brands)}
        if brand_id not in allowed_ids:
            raise HTTPException(status_code=400, detail="Невірна колекція")
        parsed_article_id = _optional_form_int(article_id)
        _brand, _collection, article = await _resolve_catalog_choice(
            session, brand_id=brand_id, article_id=parsed_article_id
        )
        from_swatch = sale_is_from_swatch(client, brand_id, all_brands)

        try:
            qty = Decimal(quantity.replace(",", ".").strip())
        except InvalidOperation as exc:
            raise HTTPException(status_code=400, detail="Невірна кількість") from exc
        if qty <= 0:
            raise HTTPException(status_code=400, detail="Кількість має бути більше 0")

        try:
            sale_date = date_cls.fromisoformat(sold_at.strip())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Невірна дата продажу") from exc

        await SaleRepository(session).create(
            manager_id=target_manager_id,
            client_id=client_id,
            brand_id=brand_id,
            quantity=qty,
            sold_at=sale_date,
            comment=comment.strip() or None,
            from_swatch=from_swatch,
            article_id=article.id if article is not None else None,
        )
        await session.commit()
        invalidate_sales_analytics_cache()
        safe_return = return_url if return_url.startswith("/analytics") else "/analytics?section=sales"
        return RedirectResponse(safe_return, status_code=303)

    def _reserves_redirect(return_manager_id: str = "") -> str:
        if return_manager_id.strip().isdigit():
            return f"/reserves?manager_id={return_manager_id.strip()}"
        return "/reserves"

    @app.get("/reserves", response_class=HTMLResponse)
    async def reserves_page(
        request: Request,
        session: AsyncSession = Depends(get_session),
        service: DashboardService = Depends(dashboard_service),
        _auth: Response | None = Depends(require_auth),
        page: int = 1,
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        require_nav(user, "reserves")
        manager_id = reserves_scope_manager_id(
            user, query_int(request, "manager_id")
        )
        managers = (
            await service.list_managers()
            if can_filter_reserves_managers(user)
            else []
        )

        now = datetime.now(timezone.utc)
        per_page = DashboardService.RESERVES_PER_PAGE
        reserves_view = query_str(request, "view") or "active"
        if reserves_view not in {"active", "history"}:
            reserves_view = "active"
        is_history = reserves_view == "history"
        if is_history:
            filters = [ReserveRepository.list_history_filter(now)]
            order_by = (
                func.coalesce(
                    Reserve.sold_at,
                    Reserve.cancelled_at,
                    Reserve.expires_at,
                ).desc(),
                Reserve.id.desc(),
            )
        else:
            filters = list(ReserveRepository.list_visible_filter(now))
            order_by = (
                Reserve.sold_at.asc().nullsfirst(),
                Reserve.expires_at.asc(),
            )
        if manager_id is not None:
            filters.append(Reserve.manager_id == manager_id)

        total_result = await session.execute(
            select(func.count()).select_from(Reserve).where(*filters)
        )
        total = int(total_result.scalar_one())
        total_pages = max(1, (total + per_page - 1) // per_page)
        page = max(1, min(page, total_pages))
        offset = (page - 1) * per_page

        stmt = (
            select(Reserve)
            .where(*filters)
            .options(
                selectinload(Reserve.manager),
                selectinload(Reserve.created_by),
                selectinload(Reserve.client),
                selectinload(Reserve.region),
            )
            .order_by(*order_by)
            .limit(per_page)
            .offset(offset)
        )
        result = await session.execute(stmt)
        reserves = list(result.scalars().all())

        return templates.TemplateResponse(
            request,
            "reserves.html",
            page_ctx(
                user,
                active_nav="reserves",
                reserves=reserves,
                managers=managers,
                selected_manager_id=manager_id,
                show_reserves_manager=show_reserves_manager_column(user),
                can_filter_reserves=can_filter_reserves_managers(user),
                page=page,
                total_pages=total_pages,
                reserves_total=total,
                reserves_view=reserves_view,
            ),
        )

    @app.post("/reserves/new")
    async def reserves_create(
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth: Response | None = Depends(require_auth),
        region_id: int = Form(...),
        client_id: int = Form(...),
        material: str = Form(""),
        brand_id: str = Form(""),
        article_id: str = Form(""),
        quantity: str = Form(...),
        manager_id: str = Form(""),
        return_manager_id: str = Form(""),
    ) -> Response:
        user = await load_web_user(request, session)
        require_nav(user, "reserves")
        require_reserve_create(user)

        requested_manager_id = (
            int(manager_id.strip())
            if can_pick_reserve_manager(user) and manager_id.strip().isdigit()
            else None
        )
        if can_pick_reserve_manager(user) and requested_manager_id is None:
            raise HTTPException(status_code=400, detail="Оберіть менеджера")

        try:
            target_manager_id = resolve_reserve_form_manager_id(
                user, requested_manager_id
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Оберіть менеджера") from exc

        if can_pick_reserve_manager(user):
            allowed = {
                u.id
                for u in filter_regional_managers(
                    await UserRepository(session).list_all()
                )
            }
            if target_manager_id not in allowed:
                raise HTTPException(status_code=400, detail="Невірний менеджер")

        region = await RegionRepository(session).get_by_id(region_id)
        if region is None or region.manager_id != target_manager_id:
            raise HTTPException(status_code=400, detail="Невірна область")

        client = await ClientRepository(session).get_by_id(client_id)
        if (
            client is None
            or client.manager_id != target_manager_id
            or client.region_id != region_id
        ):
            raise HTTPException(status_code=400, detail="Невірний клієнт")

        parsed_article_id = _optional_form_int(article_id)
        parsed_brand_id = _optional_form_int(brand_id)
        article = None
        collection = None
        if parsed_brand_id is not None:
            _brand, collection, article = await _resolve_catalog_choice(
                session, brand_id=parsed_brand_id, article_id=parsed_article_id
            )
        material_text = material.strip()
        if article is not None:
            from utils.catalog import reserve_material_label

            material_text = reserve_material_label(
                collection.name if collection is not None else "",
                article.code,
            )
        if not material_text:
            raise HTTPException(status_code=400, detail="Оберіть артикул")

        try:
            qty = Decimal(quantity.replace(",", ".").strip())
        except InvalidOperation as exc:
            raise HTTPException(status_code=400, detail="Невірна кількість") from exc
        if qty <= 0:
            raise HTTPException(status_code=400, detail="Кількість має бути більше 0")

        repo = ReserveRepository(session)
        reserve = await repo.create(
            manager_id=target_manager_id,
            region_id=region_id,
            client_id=client_id,
            material=material_text,
            quantity=qty,
            created_by_id=user.id,
            article_id=article.id if article is not None else None,
        )
        creator = await session.get(User, user.id)
        await session.commit()

        if settings.bot_token.strip():
            users = await UserRepository(session).list_all()
            await broadcast_new_reserve(
                bot_token=settings.bot_token,
                users=users,
                reserve_id=reserve.id,
                manager_name=creator.name if creator and creator.name else "Менеджер",
                client_name=client.name,
                region_name=region.name,
                material=reserve.material,
                quantity=qty,
                expires_at=reserve.expires_at,
            )

        return RedirectResponse(_reserves_redirect(return_manager_id), status_code=303)

    @app.post("/reserves/extend")
    async def reserves_extend(
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth: Response | None = Depends(require_auth),
        reserve_id: int = Form(...),
        return_manager_id: str = Form(""),
    ) -> Response:
        user = await load_web_user(request, session)
        require_nav(user, "reserves")
        repo = ReserveRepository(session)
        reserve = await repo.get_by_id(reserve_id)
        if reserve is None:
            raise HTTPException(status_code=404, detail="Резерв не знайдено")
        assert_reserve_manage_access(user, reserve)
        if reserve.sold_at is not None:
            raise HTTPException(status_code=400, detail="Резерв уже продано")
        await repo.extend(reserve_id)
        await session.commit()
        return RedirectResponse(_reserves_redirect(return_manager_id), status_code=303)

    @app.post("/reserves/cancel")
    async def reserves_cancel(
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth: Response | None = Depends(require_auth),
        reserve_id: int = Form(...),
        return_manager_id: str = Form(""),
    ) -> Response:
        user = await load_web_user(request, session)
        require_nav(user, "reserves")
        repo = ReserveRepository(session)
        reserve = await repo.get_by_id(reserve_id)
        if reserve is None:
            raise HTTPException(status_code=404, detail="Резерв не знайдено")
        assert_reserve_manage_access(user, reserve)
        if reserve.sold_at is not None:
            raise HTTPException(status_code=400, detail="Резерв уже продано")
        await repo.cancel(reserve_id)
        await session.commit()
        return RedirectResponse(_reserves_redirect(return_manager_id), status_code=303)

    @app.post("/reserves/sale")
    async def reserves_sale(
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth: Response | None = Depends(require_auth),
        reserve_id: int = Form(...),
        brand_id: int = Form(...),
        article_id: str = Form(""),
        quantity: str = Form(...),
        return_manager_id: str = Form(""),
    ) -> Response:
        user = await load_web_user(request, session)
        require_nav(user, "reserves")

        repo = ReserveRepository(session)
        reserve = await repo.get_by_id(reserve_id)
        if reserve is None or reserve.cancelled_at is not None:
            raise HTTPException(status_code=404, detail="Резерв не знайдено")
        if reserve.sold_at is not None:
            raise HTTPException(status_code=400, detail="Резерв уже продано")
        if not can_sale_from_reserve(user, manager_id=reserve.manager_id):
            raise HTTPException(status_code=403, detail="Forbidden")

        client = await ClientRepository(session).get_by_id(reserve.client_id)
        if client is None:
            raise HTTPException(status_code=400, detail="Клієнта не знайдено")

        from bot.utils.client_brands import brands_for_client, sale_is_from_swatch
        from database.repositories.brand import BrandRepository

        all_brands = await BrandRepository(session).list_active()
        allowed_ids = {b.id for b in brands_for_client(client, all_brands)}
        if brand_id not in allowed_ids:
            raise HTTPException(status_code=400, detail="Невірна колекція")
        parsed_article_id = _optional_form_int(article_id)
        if parsed_article_id is None and reserve.article_id is not None:
            parsed_article_id = reserve.article_id
        _brand, _collection, article = await _resolve_catalog_choice(
            session, brand_id=brand_id, article_id=parsed_article_id
        )
        from_swatch = sale_is_from_swatch(client, brand_id, all_brands)

        try:
            qty = Decimal(quantity.replace(",", ".").strip())
        except InvalidOperation as exc:
            raise HTTPException(status_code=400, detail="Невірна кількість") from exc
        if qty <= 0:
            raise HTTPException(status_code=400, detail="Кількість має бути більше 0")

        today = date_cls.today()
        sold_at = date_cls(today.year, today.month, 1)
        comment = f"Продаж з резерву #{reserve.id}"

        await SaleRepository(session).create(
            manager_id=reserve.manager_id,
            client_id=reserve.client_id,
            brand_id=brand_id,
            quantity=qty,
            sold_at=sold_at,
            comment=comment,
            from_swatch=from_swatch,
            article_id=article.id if article is not None else None,
        )
        if await repo.mark_sold(reserve_id) is None:
            raise HTTPException(status_code=400, detail="Не вдалося закрити резерв")
        await session.commit()
        invalidate_sales_analytics_cache()
        return RedirectResponse(_reserves_redirect(return_manager_id), status_code=303)

    @app.get("/tasks", response_class=HTMLResponse)
    async def tasks_page(
        request: Request,
        session: AsyncSession = Depends(get_session),
        service: DashboardService = Depends(dashboard_service),
        plan_service: SalesPlanService = Depends(sales_plan_service),
        _auth: Response | None = Depends(require_auth),
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        require_nav(user, "tasks")

        today = today_kyiv()
        plan_year = query_int(request, "plan_year", default=today.year) or today.year
        plan_month = query_int(request, "plan_month", default=today.month) or today.month
        if plan_month < 1 or plan_month > 12:
            plan_month = today.month
        sales_plans_open = (
            request.query_params.get("plan_year") is not None
            or request.query_params.get("plan_month") is not None
        )

        managers = await service.list_managers()
        filter_manager_id = scoped_manager_filter(
            user, query_int(request, "manager_id")
        )
        view = _normalize_task_view(query_str(request, "view"))
        status_filter = query_str(request, "status") or (
            TASK_STATUS_ACTIVE if view == "list" else ""
        )
        if status_filter and status_filter not in (
            TASK_STATUS_ACTIVE,
            TASK_STATUS_OVERDUE,
            TASK_STATUS_COMPLETED,
        ):
            status_filter = TASK_STATUS_ACTIVE if view == "list" else ""
        kind_filter = parse_manager_task_kind_filter(query_str(request, "kind"))
        search_q = query_str(request, "q") or ""
        client_filter = query_int(request, "client_id")
        priority_filter = query_str(request, "priority") or ""
        if priority_filter not in TASK_PRIORITY_LABELS:
            priority_filter = ""
        deadline_filter = query_str(request, "deadline") or ""
        workflow_filter = query_str(request, "workflow") or ""
        if workflow_filter not in TASK_WORKFLOW_LABELS:
            workflow_filter = ""
        cal_year = query_int(request, "year", default=today.year) or today.year
        cal_month = query_int(request, "month", default=today.month) or today.month
        if cal_month < 1 or cal_month > 12:
            cal_month = today.month
        cal_day_raw = query_str(request, "cal_day") or ""
        selected_day = None
        if cal_day_raw:
            try:
                selected_day = date_cls.fromisoformat(cal_day_raw)
            except ValueError:
                selected_day = None
        open_task_id = query_int(request, "task")
        week_start = monday_of(_parse_iso_date(query_str(request, "week_start")) or today)
        notes_manager_id = filter_manager_id or (user.id if user.is_manager else None)
        week_notes = ""
        if notes_manager_id is not None:
            note = await session.scalar(
                select(TaskWeekNote).where(
                    TaskWeekNote.manager_id == notes_manager_id,
                    TaskWeekNote.week_start == week_start,
                )
            )
            week_notes = note.body if note else ""

        stmt = (
            select(Task)
            .options(
                selectinload(Task.assignee),
                selectinload(Task.created_by),
                selectinload(Task.client),
                selectinload(Task.checklist_items),
                selectinload(Task.comments).selectinload(TaskComment.author),
            )
            .order_by(
                Task.deadline.asc().nullslast(),
                Task.due_time.asc().nullslast(),
                Task.created_at.desc(),
            )
        )
        if filter_manager_id is not None:
            stmt = stmt.where(Task.assignee_id == filter_manager_id)
        stmt = stmt.limit(800)
        result = await session.execute(stmt)
        all_tasks = list(result.scalars().all())
        visible_tasks = filter_workspace_tasks(
            all_tasks,
            today=today,
            q=search_q,
            client_id=client_filter,
            kind=kind_filter,
            priority=priority_filter or None,
            deadline_key=deadline_filter or None,
            workflow=workflow_filter or None,
            status_bucket=status_filter or None if view == "list" else None,
        )

        client_repo = ClientRepository(session)
        if filter_manager_id is not None:
            clients = await client_repo.list_by_manager(filter_manager_id, is_pvc=None)
        elif user.is_manager:
            clients = await client_repo.list_by_manager(user.id, is_pvc=None)
        else:
            seen: dict[int, object] = {}
            for task in all_tasks:
                if task.client is not None:
                    seen[task.client.id] = task.client
            clients = sorted(seen.values(), key=lambda c: (c.name or "").lower())

        focus_manager = next((m for m in managers if m.id == filter_manager_id), None)
        workspace = build_task_workspace(
            visible_tasks,
            today=today,
            calendar_year=cal_year,
            calendar_month=cal_month,
            selected_day=selected_day,
            focus_manager=focus_manager,
            clients=clients,
            status_bucket=status_filter or None if view == "list" else None,
            week_start=week_start,
            week_notes=week_notes,
            notes_manager_id=notes_manager_id,
        )
        open_task = next((t for t in all_tasks if t.id == open_task_id), None)
        open_card = next((c for c in workspace.cards if c.task.id == open_task_id), None)
        if open_task is not None and open_card is None:
            open_card = _to_card(open_task, today)
        prev_month = cal_month - 1 or 12
        prev_year = cal_year if cal_month > 1 else cal_year - 1
        next_month = cal_month + 1 if cal_month < 12 else 1
        next_year = cal_year if cal_month < 12 else cal_year + 1
        stats_for_cards = build_task_workspace(
            all_tasks,
            today=today,
            calendar_year=cal_year,
            calendar_month=cal_month,
            clients=clients,
            focus_manager=focus_manager,
        )
        workspace.stats = stats_for_cards.stats

        sales_plan_progress = None
        if user.is_manager:
            sales_plan_progress = await plan_service.progress_for_manager(
                user.id,
                user.name,
                year=today.year,
                month=today.month,
            )
            plan_month_label_for_ring = uk_month_name(today.month)
        else:
            plan_month_label_for_ring = uk_month_name(plan_month)

        sales_plan_rows = []
        if can_manage_sales_plans(user):
            sales_plan_rows = await plan_service.progress_for_all_managers(
                year=plan_year,
                month=plan_month,
            )

        return templates.TemplateResponse(
            request,
            "tasks.html",
            page_ctx(
                user,
                active_nav="tasks",
                managers=managers,
                workspace=workspace,
                open_task=open_task,
                open_card=open_card,
                current_view=view,
                selected_manager_id=filter_manager_id,
                selected_kind=kind_filter,
                selected_client_id=client_filter,
                selected_priority=priority_filter,
                selected_deadline=deadline_filter,
                selected_workflow=workflow_filter,
                search_q=search_q,
                status_filter=status_filter or TASK_STATUS_ACTIVE,
                show_completed=False,
                cal_day=cal_day_raw,
                calendar_weekdays=UK_WEEKDAYS_SHORT,
                prev_cal_year=prev_year,
                prev_cal_month=prev_month,
                next_cal_year=next_year,
                next_cal_month=next_month,
                week_start=week_start.isoformat(),
                week_default_deadline=(
                    today.isoformat()
                    if week_start <= today <= week_start + timedelta(days=4)
                    else week_start.isoformat()
                ),
                workflow_choices=WORKFLOW_COLUMNS,
                priority_choices=list(TASK_PRIORITY_LABELS.items()),
                sales_plan_progress=sales_plan_progress,
                sales_plan_rows=sales_plan_rows,
                plan_year=plan_year,
                plan_month=plan_month,
                sales_plans_open=sales_plans_open,
                plan_month_label=plan_month_label_for_ring if user.is_manager else uk_month_name(plan_month),
                plan_year_display=today.year if user.is_manager else plan_year,
            ),
        )

    @app.post("/tasks/sales-plans")
    async def tasks_sales_plans_save(
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth: Response | None = Depends(require_auth),
        plan_year: int = Form(...),
        plan_month: int = Form(...),
    ) -> Response:
        user = await load_web_user(request, session)
        require_nav(user, "tasks")
        if not can_manage_sales_plans(user):
            raise HTTPException(status_code=403, detail="Forbidden")

        if plan_month < 1 or plan_month > 12:
            raise HTTPException(status_code=400, detail="Невірний місяць")

        form = await request.form()
        managers = filter_regional_managers(
            await UserRepository(session).list_all()
        )
        allowed_ids = {m.id for m in managers}
        values: dict[int, Decimal] = {}
        for m in managers:
            raw = form.get(f"plan_{m.id}", "")
            if not raw or not str(raw).strip():
                continue
            try:
                qty = Decimal(str(raw).strip().replace(",", "."))
            except InvalidOperation as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"Невірний план для {m.name}",
                ) from exc
            if qty <= 0:
                continue
            if m.id not in allowed_ids:
                continue
            values[m.id] = qty

        plan_service = SalesPlanService(session)
        await plan_service.save_plans(
            year=plan_year,
            month=plan_month,
            values=values,
            created_by_id=user.id,
        )
        await session.commit()
        return RedirectResponse(
            f"/tasks?plan_year={plan_year}&plan_month={plan_month}",
            status_code=303,
        )

    @app.post("/tasks")
    async def tasks_create(
        request: Request,
        session: AsyncSession = Depends(get_session),
        service: DashboardService = Depends(dashboard_service),
        _auth: Response | None = Depends(require_auth),
        assignee_id: int = Form(...),
        title: str = Form(...),
        deadline: str = Form(""),
        weekday: str = Form(""),
        kind: str = Form(ManagerTaskKind.GENERAL.value),
        comment: str = Form(""),
        client_id: str = Form(""),
        status: str = Form("new"),
        priority: str = Form("normal"),
        add_to_calendar: str = Form(""),
        return_view: str = Form(""),
        return_manager_id: str = Form(""),
        return_week_start: str = Form(""),
    ) -> Response:
        user = await load_web_user(request, session)
        require_nav(user, "tasks")
        require_task_create(user)

        effective_assignee_id = assignee_id if can_manage_tasks(user) else user.id

        dl = None
        if deadline.strip():
            dl = date_cls.fromisoformat(deadline.strip())
        wd = int(weekday) if weekday.strip() else None
        cid = int(client_id) if client_id.strip().isdigit() else None

        creator = await session.get(User, user.id)
        task = Task(
            assignee_id=effective_assignee_id,
            created_by_id=user.id,
            client_id=cid,
            title=title.strip(),
            comment=comment.strip() or None,
            deadline=dl,
            weekday=wd,
            kind=normalize_manager_task_kind(kind),
            status=normalize_task_workflow_status(status, completed=False, cancelled=False),
            priority=normalize_task_priority(priority),
            add_to_calendar=(
                True
                if not add_to_calendar.strip()
                else add_to_calendar.strip() in ("1", "true", "on", "yes")
            ),
        )
        session.add(task)
        await session.flush()
        assignee = await session.get(User, effective_assignee_id)
        await session.commit()
        if assignee and creator and settings.bot_token.strip():
            await notify_task_assigned(
                bot_token=settings.bot_token,
                task=task,
                assignee=assignee,
                creator=creator,
            )
        qs = tasks_page_query(
            manager_id=int(return_manager_id) if return_manager_id.strip().isdigit() else None,
            view=_normalize_task_view(return_view),
            task=task.id,
            week_start=_week_start_param(return_week_start, view=return_view),
        )
        return RedirectResponse(f"/tasks{qs}", status_code=303)

    @app.get("/tasks/{task_id}/edit", response_class=HTMLResponse)
    async def tasks_edit_page(
        request: Request,
        task_id: int,
        session: AsyncSession = Depends(get_session),
        service: DashboardService = Depends(dashboard_service),
        _auth: Response | None = Depends(require_auth),
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        require_nav(user, "tasks")
        result = await session.execute(
            select(Task).options(selectinload(Task.assignee)).where(Task.id == task_id)
        )
        task = result.scalar_one_or_none()
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        assert_task_manage_access(user, task)
        return templates.TemplateResponse(
            request,
            "task_edit.html",
            page_ctx(
                user,
                active_nav="tasks",
                task=task,
                managers=await service.list_managers(),
            ),
        )

    @app.post("/tasks/{task_id}/edit")
    async def tasks_edit_save(
        request: Request,
        task_id: int,
        session: AsyncSession = Depends(get_session),
        _auth: Response | None = Depends(require_auth),
        assignee_id: int = Form(...),
        title: str = Form(...),
        deadline: str = Form(""),
        weekday: str = Form(""),
        kind: str = Form(ManagerTaskKind.GENERAL.value),
        comment: str = Form(""),
        client_id: str = Form(""),
        status: str = Form(""),
        priority: str = Form(""),
        add_to_calendar: str = Form(""),
        return_view: str = Form(""),
        return_manager_id: str = Form(""),
        return_week_start: str = Form(""),
    ) -> Response:
        user = await load_web_user(request, session)
        require_nav(user, "tasks")

        task = await session.get(Task, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        assert_task_manage_access(user, task)

        dl = None
        if deadline.strip():
            dl = date_cls.fromisoformat(deadline.strip())
        wd = int(weekday) if weekday.strip() else None

        task.assignee_id = assignee_id if can_manage_tasks(user) else user.id
        task.title = title.strip()
        task.deadline = dl
        task.weekday = wd
        task.kind = normalize_manager_task_kind(kind)
        task.comment = comment.strip() or None
        task.client_id = int(client_id) if client_id.strip().isdigit() else None
        if status.strip():
            apply_workflow_status(task, status.strip())
        if priority.strip():
            task.priority = normalize_task_priority(priority)
        task.add_to_calendar = add_to_calendar.strip() in ("1", "true", "on", "yes")
        await session.commit()
        qs = tasks_page_query(
            manager_id=int(return_manager_id) if return_manager_id.strip().isdigit() else None,
            view=_normalize_task_view(return_view),
            week_start=_week_start_param(return_week_start, view=return_view),
        )
        return RedirectResponse(f"/tasks{qs}", status_code=303)

    @app.post("/tasks/complete")
    async def tasks_complete(
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth: Response | None = Depends(require_auth),
        task_id: int = Form(...),
        return_manager_id: str = Form(""),
        return_show_completed: str = Form(""),
        return_status: str = Form(""),
        return_kind: str = Form(""),
        return_view: str = Form(""),
        return_week_start: str = Form(""),
    ) -> Response:
        user = await load_web_user(request, session)
        require_nav(user, "tasks")
        t = await session.get(Task, task_id)
        if t is None:
            raise HTTPException(status_code=404, detail="Task not found")
        assert_task_manage_access(user, t)
        if t.deleted_at is None:
            apply_workflow_status(t, "done")
            await session.commit()
        qs = tasks_page_query(
            manager_id=int(return_manager_id.strip())
            if return_manager_id.strip().isdigit()
            else None,
            status=return_status.strip() or None,
            kind=return_kind.strip() or None,
            view=_normalize_task_view(return_view) if return_view.strip() else None,
            week_start=_week_start_param(return_week_start, view=return_view),
            show_completed=return_show_completed.strip()
            in ("1", "true", "yes", "on"),
        )
        return RedirectResponse(f"/tasks{qs}", status_code=303)

    @app.post("/tasks/status")
    async def tasks_set_status(
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth: Response | None = Depends(require_auth),
        task_id: int = Form(...),
        status: str = Form(...),
        return_view: str = Form("week"),
        return_manager_id: str = Form(""),
        return_week_start: str = Form(""),
    ) -> Response:
        user = await load_web_user(request, session)
        require_nav(user, "tasks")
        t = await session.get(Task, task_id)
        if t is None:
            raise HTTPException(status_code=404, detail="Task not found")
        assert_task_manage_access(user, t)
        apply_workflow_status(t, status)
        await session.commit()
        qs = tasks_page_query(
            manager_id=int(return_manager_id) if return_manager_id.strip().isdigit() else None,
            view=_normalize_task_view(return_view),
            task=t.id,
            week_start=_week_start_param(return_week_start, view=return_view),
        )
        return RedirectResponse(f"/tasks{qs}", status_code=303)

    @app.post("/tasks/{task_id}/checklist")
    async def tasks_toggle_checklist(
        request: Request,
        task_id: int,
        session: AsyncSession = Depends(get_session),
        _auth: Response | None = Depends(require_auth),
        item_id: int = Form(...),
        is_done: str = Form("1"),
        return_view: str = Form(""),
        return_manager_id: str = Form(""),
        return_week_start: str = Form(""),
    ) -> Response:
        user = await load_web_user(request, session)
        require_nav(user, "tasks")
        task = await session.get(Task, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        assert_task_manage_access(user, task)
        item = await session.get(TaskChecklistItem, item_id)
        if item is None or item.task_id != task_id:
            raise HTTPException(status_code=404, detail="Item not found")
        item.is_done = is_done.strip() not in ("0", "false", "")
        await session.commit()
        qs = tasks_page_query(
            manager_id=int(return_manager_id) if return_manager_id.strip().isdigit() else None,
            view=_normalize_task_view(return_view),
            task=task_id,
            week_start=_week_start_param(return_week_start, view=return_view),
        )
        return RedirectResponse(f"/tasks{qs}", status_code=303)

    @app.post("/tasks/{task_id}/checklist/add")
    async def tasks_add_checklist(
        request: Request,
        task_id: int,
        session: AsyncSession = Depends(get_session),
        _auth: Response | None = Depends(require_auth),
        title: str = Form(...),
        return_view: str = Form(""),
        return_manager_id: str = Form(""),
        return_week_start: str = Form(""),
    ) -> Response:
        user = await load_web_user(request, session)
        require_nav(user, "tasks")
        task = await session.get(Task, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        assert_task_manage_access(user, task)
        text = title.strip()
        if not text:
            raise HTTPException(status_code=400, detail="Вкажіть пункт")
        session.add(TaskChecklistItem(task_id=task_id, title=text, sort_order=100))
        await session.commit()
        qs = tasks_page_query(
            manager_id=int(return_manager_id) if return_manager_id.strip().isdigit() else None,
            view=_normalize_task_view(return_view),
            task=task_id,
            week_start=_week_start_param(return_week_start, view=return_view),
        )
        return RedirectResponse(f"/tasks{qs}", status_code=303)

    @app.post("/tasks/{task_id}/comments")
    async def tasks_add_comment(
        request: Request,
        task_id: int,
        session: AsyncSession = Depends(get_session),
        _auth: Response | None = Depends(require_auth),
        body: str = Form(...),
        return_view: str = Form(""),
        return_manager_id: str = Form(""),
        return_week_start: str = Form(""),
    ) -> Response:
        user = await load_web_user(request, session)
        require_nav(user, "tasks")
        task = await session.get(Task, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        text = body.strip()
        if not text:
            raise HTTPException(status_code=400, detail="Порожній коментар")
        session.add(TaskComment(task_id=task_id, author_id=user.id, body=text))
        await session.commit()
        qs = tasks_page_query(
            manager_id=int(return_manager_id) if return_manager_id.strip().isdigit() else None,
            view=_normalize_task_view(return_view),
            task=task_id,
            week_start=_week_start_param(return_week_start, view=return_view),
        )
        return RedirectResponse(f"/tasks{qs}", status_code=303)

    @app.post("/tasks/delete")
    async def tasks_delete(
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth: Response | None = Depends(require_auth),
        task_id: int = Form(...),
        return_manager_id: str = Form(""),
        return_show_completed: str = Form(""),
        return_status: str = Form(""),
        return_kind: str = Form(""),
        return_view: str = Form(""),
        return_week_start: str = Form(""),
    ) -> Response:
        user = await load_web_user(request, session)
        require_nav(user, "tasks")
        t = await session.get(Task, task_id)
        if t is None:
            raise HTTPException(status_code=404, detail="Task not found")
        assert_task_manage_access(user, t)
        apply_workflow_status(t, "cancelled")
        await session.commit()
        qs = tasks_page_query(
            manager_id=int(return_manager_id.strip())
            if return_manager_id.strip().isdigit()
            else None,
            status=return_status.strip() or None,
            kind=return_kind.strip() or None,
            view=_normalize_task_view(return_view) if return_view.strip() else None,
            week_start=_week_start_param(return_week_start, view=return_view),
            show_completed=return_show_completed.strip()
            in ("1", "true", "yes", "on"),
        )
        return RedirectResponse(f"/tasks{qs}", status_code=303)

    @app.post("/tasks/week-notes")
    async def tasks_week_notes_save(
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth: Response | None = Depends(require_auth),
        body: str = Form(""),
        week_start: str = Form(""),
        manager_id: str = Form(""),
        return_manager_id: str = Form(""),
    ) -> Response:
        user = await load_web_user(request, session)
        require_nav(user, "tasks")
        start = monday_of(_parse_iso_date(week_start) or today_kyiv())
        if can_filter_managers(user) and manager_id.strip().isdigit():
            target_id = int(manager_id)
        else:
            target_id = user.id
        scoped = scoped_manager_filter(user, target_id)
        if scoped is not None:
            target_id = scoped
        text = body.replace("\r\n", "\n").strip()
        note = await session.scalar(
            select(TaskWeekNote).where(
                TaskWeekNote.manager_id == target_id,
                TaskWeekNote.week_start == start,
            )
        )
        if note is None:
            session.add(TaskWeekNote(manager_id=target_id, week_start=start, body=text))
        else:
            note.body = text
        await session.commit()
        if request.headers.get("x-requested-with") == "fetch":
            return Response(status_code=204)
        qs = tasks_page_query(
            manager_id=int(return_manager_id) if return_manager_id.strip().isdigit() else None,
            view="week",
            week_start=start.isoformat(),
        )
        return RedirectResponse(f"/tasks{qs}", status_code=303)
