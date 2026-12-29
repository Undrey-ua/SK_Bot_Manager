from __future__ import annotations

import asyncio
import hashlib
import secrets
from datetime import date as date_cls
from pathlib import Path
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware

from bot.container import build_container
from config.settings import Settings, get_settings
from database.models import STAND_TRANSFER_OPERATION_LABELS, UserRole
from web.auth import (
    LoginRequired,
    assert_client_access,
    assert_visit_access,
    ensure_authenticated,
    get_first_admin,
    load_user_by_telegram_id,
    require_nav,
    set_session_user,
)
from web.deps import query_int, query_str
from web.home_sections import build_home_sections
from web.page_context import load_web_user, page_ctx, scoped_manager_filter
from web.roles import (
    can_filter_managers,
    data_owner_manager_id,
    nav_allowed,
    show_pvc_clients_nav,
    show_stand_clients_nav,
)
from web.services.clients_filter import ClientFilters, build_client_filter_options
from web.services.dashboard import DashboardService
from bot.utils.roles import credited_manager_name
from config.team import is_regional_manager
from config.work_scope import work_scope_label
from web.services.user_admin import user_nav_access_display, user_role_label, user_roles_display
from utils.brand_catalog import brand_filter_choices, trade_mark_label
from web.client_geo import (
    client_city,
    client_display_city,
    client_display_comment,
    client_display_legal_name,
)
from web.client_sales_periods import (
    CLIENT_SALES_PERIOD_KINDS,
    CLIENT_SALES_PERIOD_LABELS,
    resolve_client_sales_period,
)
from web.clients_pdf import build_clients_pdf, clients_pdf_filename
from web.visit_periods import (
    parse_visit_period,
    parse_visit_type_filter,
    visit_year_options,
    visits_filename_with_type,
    visits_page_query,
    visits_title_with_type,
    week_options,
)
from database.repositories.reserve import ReserveRepository
from database.repositories.task import TaskRepository
from utils.perf import PerfMiddleware, perf_span
from web.visits_pdf import (
    build_visit_detail_pdf,
    build_visits_pdf,
    copy_reserve_for_pdf,
    copy_task_for_pdf,
    copy_visit_for_pdf,
    load_visit_photo_bytes,
)
from web.utils import (
    UK_MONTHS,
    WEEKDAY_LABELS,
    client_has_equipment,
    client_stands,
    format_date,
    format_dt,
    format_visit_date,
    format_qty,
    reserve_extension_label,
    format_signed_pct,
    format_signed_qty,
    task_label,
    tasks_page_query,
    user_initials,
    visit_type_label,
    MANAGER_TASK_KIND_CHOICES,
    manager_task_kind_label,
    parse_manager_task_kind_filter,
)
from visit_task_labels import refresh_visit_task_labels
from web.roles import can_manage_reserve, can_manage_task, can_sale_from_reserve
from web.services.tasks_board import (
    TASK_STATUS_ACTIVE,
    TASK_STATUS_COMPLETED,
    TASK_STATUS_OVERDUE,
    build_tasks_board,
)

WEB_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))
templates.env.globals.update(
    task_label=task_label,
    visit_type_label=visit_type_label,
    format_dt=format_dt,
    format_visit_date=format_visit_date,
    client_stands=client_stands,
    client_city=client_city,
    client_display_city=client_display_city,
    client_display_comment=client_display_comment,
    client_display_legal_name=client_display_legal_name,
    format_qty=format_qty,
    reserve_extension_label=reserve_extension_label,
    format_signed_qty=format_signed_qty,
    format_signed_pct=format_signed_pct,
    uk_months=UK_MONTHS,
    weekday_labels=WEEKDAY_LABELS,
    format_date=format_date,
    user_initials=user_initials,
    tasks_page_query=tasks_page_query,
    visits_page_query=visits_page_query,
    manager_task_kind_label=manager_task_kind_label,
    manager_task_kind_choices=MANAGER_TASK_KIND_CHOICES,
    can_manage_task=can_manage_task,
    can_manage_reserve=can_manage_reserve,
    can_sale_from_reserve=can_sale_from_reserve,
    user_role_label=user_role_label,
    user_roles_display=user_roles_display,
    user_nav_access_display=user_nav_access_display,
    is_regional_manager=is_regional_manager,
    work_scope_label=work_scope_label,
    credited_manager_name=credited_manager_name,
    brand_label=trade_mark_label,
    stand_transfer_operation_label=lambda op: STAND_TRANSFER_OPERATION_LABELS.get(
        op, op
    ),
)

container = build_container()


def session_secret(settings: Settings) -> str:
    if settings.dashboard_secret_key.strip():
        return settings.dashboard_secret_key.strip()
    return hashlib.sha256(
        f"sk-dashboard:{settings.dashboard_password}".encode()
    ).hexdigest()


def _no_cache_html(response: HTMLResponse) -> HTMLResponse:
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    return response


def _pdf_attachment(content: bytes, filename: str) -> Response:
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _clients_pdf_query(filters: ClientFilters, *, is_pvc: bool) -> str:
    params: list[tuple[str, str]] = []
    if filters.manager_id is not None:
        params.append(("manager_id", str(filters.manager_id)))
    if filters.region_id is not None:
        params.append(("region_id", str(filters.region_id)))
    if filters.city:
        params.append(("city", filters.city))
    if not is_pvc and filters.stand_id is not None:
        params.append(("stand_id", str(filters.stand_id)))
    return ("?" + urlencode(params)) if params else ""


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="SK Bot Manager — Панель керівника", docs_url=None, redoc_url=None)

    @app.get("/health")
    async def health() -> dict[str, str]:
        """Швидка перевірка для Railway (без БД і сесії)."""
        return {"status": "ok"}

    app.add_middleware(GZipMiddleware, minimum_size=500)
    app.add_middleware(
        SessionMiddleware,
        secret_key=session_secret(settings),
        session_cookie="sk_dashboard",
        max_age=60 * 60 * 24 * 14,
        https_only=False,
    )
    app.add_middleware(PerfMiddleware)

    @app.exception_handler(LoginRequired)
    async def login_required_handler(_request: Request, exc: LoginRequired) -> RedirectResponse:
        return RedirectResponse(exc.url, status_code=303)

    app.mount("/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static")

    _favicon_path = WEB_DIR / "static" / "favicon.svg"

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> FileResponse:
        return FileResponse(_favicon_path, media_type="image/svg+xml")

    async def get_session() -> AsyncSession:
        async with container.session_factory() as session:
            yield session

    def dashboard_service(session: AsyncSession = Depends(get_session)) -> DashboardService:
        return DashboardService(session)

    def require_auth(request: Request) -> None:
        ensure_authenticated(request)

    @app.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request):
        if request.session.get("authenticated") and request.session.get("user_id"):
            return RedirectResponse("/", status_code=303)
        return templates.TemplateResponse(
            request,
            "login.html",
            {"error": request.query_params.get("error")},
        )

    @app.post("/login")
    async def login_submit(
        request: Request,
        session: AsyncSession = Depends(get_session),
        password: str = Form(...),
        telegram_id: str = Form(""),
    ):
        tg_raw = telegram_id.strip()
        if tg_raw:
            manager_pwd = settings.dashboard_password
            if not manager_pwd or not secrets.compare_digest(password, manager_pwd):
                return RedirectResponse("/login?error=1", status_code=303)
            try:
                tg = int(tg_raw)
            except ValueError:
                return RedirectResponse("/login?error=telegram", status_code=303)
            user = await load_user_by_telegram_id(session, tg)
            if user is None:
                return RedirectResponse("/login?error=unknown", status_code=303)
            if user.role == UserRole.SALES_MANAGER.value and user.supervisor_id is None:
                return RedirectResponse("/login?error=no_supervisor", status_code=303)
            set_session_user(request, user)
            return RedirectResponse("/", status_code=303)

        admin_pwd = settings.dashboard_admin_password
        if not admin_pwd:
            return RedirectResponse("/login?error=manager_telegram", status_code=303)
        if not secrets.compare_digest(password, admin_pwd):
            return RedirectResponse("/login?error=1", status_code=303)

        admin = None
        if settings.dashboard_admin_telegram_id is not None:
            admin = await load_user_by_telegram_id(
                session, settings.dashboard_admin_telegram_id
            )
            if admin is None or admin.role != UserRole.ADMIN.value:
                return RedirectResponse("/login?error=no_admin", status_code=303)
        else:
            admin = await get_first_admin(session)
            if admin is None:
                return RedirectResponse("/login?error=no_admin", status_code=303)

        set_session_user(request, admin)
        return RedirectResponse("/", status_code=303)

    @app.get("/logout")
    async def logout(request: Request):
        request.session.clear()
        return RedirectResponse("/login", status_code=303)

    @app.get("/", response_class=HTMLResponse)
    async def home_page(
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth: Response | None = Depends(require_auth),
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        return templates.TemplateResponse(
            request,
            "home.html",
            page_ctx(
                user,
                active_nav="home",
                home_sections=build_home_sections(user),
            ),
        )

    @app.get("/visits", response_class=HTMLResponse)
    async def visits_page(
        request: Request,
        session: AsyncSession = Depends(get_session),
        service: DashboardService = Depends(dashboard_service),
        _auth: Response | None = Depends(require_auth),
        page: int = 1,
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        if user.is_sales_manager and not nav_allowed(user, "visits"):
            return RedirectResponse("/", status_code=303)
        require_nav(user, "visits")
        manager_id = scoped_manager_filter(user, query_int(request, "manager_id"))
        visit_type = parse_visit_type_filter(query_str(request, "visit_type"))
        period_filter = parse_visit_period(
            period=query_str(request, "period"),
            week=query_int(request, "week"),
            year=query_int(request, "year"),
        )
        visits, total, page, total_pages = await service.list_visits(
            manager_id=manager_id,
            visit_type=visit_type,
            start_at=period_filter.start_at,
            end_at=period_filter.end_at,
            page=page,
        )
        pdf_qs = visits_page_query(
            manager_id=manager_id,
            visit_type=visit_type,
            year=period_filter.selected_year,
            period=period_filter.period,
            week=period_filter.week,
        )
        week_cap = (
            period_filter.current_week
            if period_filter.iso_year == period_filter.current_year
            else None
        )

        return templates.TemplateResponse(
            request,
            "visits.html",
            page_ctx(
                user,
                active_nav="visits",
                visits=visits,
                managers=await service.list_managers() if can_filter_managers(user) else [],
                stats=await service.visit_stats(
                    manager_id=manager_id, visit_type=visit_type
                ),
                selected_manager_id=manager_id,
                selected_visit_type=visit_type,
                selected_year=period_filter.selected_year,
                selected_period=period_filter.period,
                selected_week=period_filter.week,
                current_iso_year=period_filter.current_year,
                year_choices=visit_year_options(period_filter.current_year),
                week_choices=week_options(period_filter.iso_year, up_to_week=week_cap),
                visits_pdf_url=f"/visits.pdf{pdf_qs}",
                page=page,
                total_pages=total_pages,
                total=total,
            ),
        )

    @app.get("/visits.pdf")
    async def visits_pdf(
        request: Request,
        session: AsyncSession = Depends(get_session),
        service: DashboardService = Depends(dashboard_service),
        _auth: Response | None = Depends(require_auth),
    ) -> Response:
        user = await load_web_user(request, session)
        require_nav(user, "visits")
        manager_id = scoped_manager_filter(user, query_int(request, "manager_id"))
        visit_type = parse_visit_type_filter(query_str(request, "visit_type"))
        period_filter = parse_visit_period(
            period=query_str(request, "period"),
            week=query_int(request, "week"),
            year=query_int(request, "year"),
        )
        visits = await service.list_visits_export(
            manager_id=manager_id,
            visit_type=visit_type,
            start_at=period_filter.start_at,
            end_at=period_filter.end_at,
        )
        include_week_extras = period_filter.week is not None
        completed_tasks = []
        week_reserves = []
        if (
            include_week_extras
            and period_filter.start_at is not None
            and period_filter.end_at is not None
        ):
            completed_tasks = await TaskRepository(session).list_completed_in_range(
                start_at=period_filter.start_at,
                end_at=period_filter.end_at,
                assignee_id=manager_id,
            )
            week_reserves = await ReserveRepository(session).list_created_in_range(
                start_at=period_filter.start_at,
                end_at=period_filter.end_at,
                manager_id=manager_id,
            )
        show_manager = can_filter_managers(user)
        frozen_visits = [copy_visit_for_pdf(visit) for visit in visits]
        frozen_tasks = [copy_task_for_pdf(task) for task in completed_tasks]
        frozen_reserves = [copy_reserve_for_pdf(reserve) for reserve in week_reserves]
        try:
            async with perf_span("pdf.visits"):
                pdf_bytes = await asyncio.to_thread(
                    build_visits_pdf,
                    title=visits_title_with_type(period_filter.title, visit_type),
                    visits=frozen_visits,
                    show_manager=show_manager,
                    completed_tasks=frozen_tasks,
                    week_reserves=frozen_reserves,
                    include_week_extras=include_week_extras,
                )
        except FileNotFoundError as e:
            raise HTTPException(status_code=500, detail=str(e)) from e
        return _pdf_attachment(
            pdf_bytes, visits_filename_with_type(period_filter.filename, visit_type)
        )

    @app.get("/visits/{visit_id}", response_class=HTMLResponse)
    async def visit_detail(
        request: Request,
        visit_id: int,
        session: AsyncSession = Depends(get_session),
        service: DashboardService = Depends(dashboard_service),
        _auth: Response | None = Depends(require_auth),
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        require_nav(user, "visits")
        await assert_visit_access(session, user, visit_id)
        visit = await service.get_visit(visit_id)
        if visit is None:
            raise HTTPException(status_code=404, detail="Візит не знайдено")
        return templates.TemplateResponse(
            request,
            "visit_detail.html",
            page_ctx(user, active_nav="visits", visit=visit),
        )

    @app.get("/visits/{visit_id}/pdf")
    async def visit_detail_pdf(
        request: Request,
        visit_id: int,
        session: AsyncSession = Depends(get_session),
        service: DashboardService = Depends(dashboard_service),
        _auth: Response | None = Depends(require_auth),
    ) -> Response:
        user = await load_web_user(request, session)
        require_nav(user, "visits")
        await assert_visit_access(session, user, visit_id)
        visit = await service.get_visit(visit_id)
        if visit is None:
            raise HTTPException(status_code=404, detail="Візит не знайдено")
        photo_bytes = await load_visit_photo_bytes(visit)
        frozen_visit = copy_visit_for_pdf(visit)
        try:
            async with perf_span("pdf.visit_detail"):
                pdf_bytes = await asyncio.to_thread(
                    build_visit_detail_pdf,
                    visit=frozen_visit,
                    show_manager=can_filter_managers(user),
                    photo_bytes=photo_bytes,
                )
        except FileNotFoundError as e:
            raise HTTPException(status_code=500, detail=str(e)) from e
        return _pdf_attachment(pdf_bytes, f"visit-{visit.id}.pdf")

    from web.routes_extra import register_extra_routes

    register_extra_routes(
        app,
        templates=templates,
        get_session=get_session,
        require_auth=require_auth,
        dashboard_service=dashboard_service,
    )

    async def _render_clients_list(
        request: Request,
        service: DashboardService,
        user,
        *,
        is_potential_section: bool,
        is_pvc_section: bool,
        page: int,
    ) -> HTMLResponse:
        stands = await service.list_active_stands()
        is_potential = is_potential_section
        filters = ClientFilters(
            manager_id=scoped_manager_filter(user, query_int(request, "manager_id")),
            region_id=query_int(request, "region_id"),
            city=query_str(request, "city"),
            stand_id=None if is_pvc_section else query_int(request, "stand_id"),
            is_potential=is_potential,
            is_pvc=is_pvc_section,
        )
        owner = data_owner_manager_id(user)
        filter_pool_manager = filters.manager_id
        if not can_filter_managers(user):
            filter_pool_manager = owner
        filter_clients_pool = await service.list_clients_for_filters(
            manager_id=filter_pool_manager,
            is_potential=is_potential,
            is_pvc=is_pvc_section,
        )
        clients, clients_total, page, total_pages = await service.list_clients_page(
            filters,
            page=page,
        )
        filter_options = build_client_filter_options(
            filter_clients_pool,
            [] if is_pvc_section else stands,
            manager_id=filters.manager_id,
            region_id=filters.region_id,
        )
        has_filters = any(
            [
                filters.manager_id is not None,
                filters.region_id is not None,
                filters.city,
                filters.stand_id is not None,
            ]
        )
        if is_pvc_section:
            list_base_path = (
                "/clients/pvc/potential" if is_potential_section else "/clients/pvc"
            )
        else:
            list_base_path = "/clients/potential" if is_potential_section else "/clients"
        return templates.TemplateResponse(
            request,
            "clients.html",
            page_ctx(
                user,
                active_nav="clients",
                clients_subsection="potential" if is_potential_section else "active",
                is_potential_section=is_potential_section,
                is_pvc_section=is_pvc_section,
                clients=clients,
                clients_total=clients_total,
                managers=await service.list_managers() if can_filter_managers(user) else [],
                filter_regions=filter_options.regions,
                filter_cities=filter_options.cities,
                filter_stands=filter_options.stands,
                selected_manager_id=filters.manager_id,
                selected_region_id=filters.region_id,
                selected_city=filters.city,
                selected_stand_id=filters.stand_id,
                has_filters=has_filters,
                list_base_path=list_base_path,
                clients_pdf_url=f"{list_base_path}.pdf{_clients_pdf_query(filters, is_pvc=is_pvc_section)}",
                page=page,
                total_pages=total_pages,
            ),
        )

    @app.get("/clients", response_class=HTMLResponse)
    async def clients_page(
        request: Request,
        session: AsyncSession = Depends(get_session),
        service: DashboardService = Depends(dashboard_service),
        _auth: Response | None = Depends(require_auth),
        page: int = 1,
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        require_nav(user, "clients")
        if not show_stand_clients_nav(user):
            raise HTTPException(status_code=403, detail="Forbidden")
        return await _render_clients_list(
            request,
            service,
            user,
            is_potential_section=False,
            is_pvc_section=False,
            page=page,
        )

    @app.get("/clients/potential", response_class=HTMLResponse)
    async def potential_clients_page(
        request: Request,
        session: AsyncSession = Depends(get_session),
        service: DashboardService = Depends(dashboard_service),
        _auth: Response | None = Depends(require_auth),
        page: int = 1,
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        require_nav(user, "clients")
        if not show_stand_clients_nav(user):
            raise HTTPException(status_code=403, detail="Forbidden")
        return await _render_clients_list(
            request,
            service,
            user,
            is_potential_section=True,
            is_pvc_section=False,
            page=page,
        )

    @app.get("/clients/pvc", response_class=HTMLResponse)
    async def pvc_clients_page(
        request: Request,
        session: AsyncSession = Depends(get_session),
        service: DashboardService = Depends(dashboard_service),
        _auth: Response | None = Depends(require_auth),
        page: int = 1,
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        require_nav(user, "clients")
        if not show_pvc_clients_nav(user):
            raise HTTPException(status_code=403, detail="Forbidden")
        return await _render_clients_list(
            request,
            service,
            user,
            is_potential_section=False,
            is_pvc_section=True,
            page=page,
        )

    @app.get("/clients/pvc/potential", response_class=HTMLResponse)
    async def pvc_potential_clients_page(
        request: Request,
        session: AsyncSession = Depends(get_session),
        service: DashboardService = Depends(dashboard_service),
        _auth: Response | None = Depends(require_auth),
        page: int = 1,
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        require_nav(user, "clients")
        if not show_pvc_clients_nav(user):
            raise HTTPException(status_code=403, detail="Forbidden")
        return await _render_clients_list(
            request,
            service,
            user,
            is_potential_section=True,
            is_pvc_section=True,
            page=page,
        )

    async def _export_clients_pdf(
        request: Request,
        session: AsyncSession,
        service: DashboardService,
        *,
        is_potential_section: bool,
        is_pvc_section: bool,
    ) -> Response:
        user = await load_web_user(request, session)
        require_nav(user, "clients")
        if is_pvc_section:
            if not show_pvc_clients_nav(user):
                raise HTTPException(status_code=403, detail="Forbidden")
        elif not show_stand_clients_nav(user):
            raise HTTPException(status_code=403, detail="Forbidden")
        filters = ClientFilters(
            manager_id=scoped_manager_filter(user, query_int(request, "manager_id")),
            region_id=query_int(request, "region_id"),
            city=query_str(request, "city"),
            stand_id=None if is_pvc_section else query_int(request, "stand_id"),
            is_potential=is_potential_section,
            is_pvc=is_pvc_section,
        )
        clients = await service.list_clients_export(filters)
        manager_name, region_name, city, stand_name = (
            await service.resolve_client_filter_names(filters)
        )
        try:
            pdf_bytes = build_clients_pdf(
                clients=clients,
                is_potential=is_potential_section,
                is_pvc=is_pvc_section,
                show_manager=can_filter_managers(user),
                manager_name=manager_name,
                region_name=region_name,
                city=city,
                stand_name=stand_name,
            )
        except FileNotFoundError as e:
            raise HTTPException(status_code=500, detail=str(e)) from e
        return _pdf_attachment(
            pdf_bytes,
            clients_pdf_filename(
                is_potential=is_potential_section, is_pvc=is_pvc_section
            ),
        )

    @app.get("/clients.pdf")
    async def clients_pdf(
        request: Request,
        session: AsyncSession = Depends(get_session),
        service: DashboardService = Depends(dashboard_service),
        _auth: Response | None = Depends(require_auth),
    ) -> Response:
        return await _export_clients_pdf(
            request,
            session,
            service,
            is_potential_section=False,
            is_pvc_section=False,
        )

    @app.get("/clients/potential.pdf")
    async def potential_clients_pdf(
        request: Request,
        session: AsyncSession = Depends(get_session),
        service: DashboardService = Depends(dashboard_service),
        _auth: Response | None = Depends(require_auth),
    ) -> Response:
        return await _export_clients_pdf(
            request,
            session,
            service,
            is_potential_section=True,
            is_pvc_section=False,
        )

    @app.get("/clients/pvc.pdf")
    async def pvc_clients_pdf(
        request: Request,
        session: AsyncSession = Depends(get_session),
        service: DashboardService = Depends(dashboard_service),
        _auth: Response | None = Depends(require_auth),
    ) -> Response:
        return await _export_clients_pdf(
            request,
            session,
            service,
            is_potential_section=False,
            is_pvc_section=True,
        )

    @app.get("/clients/pvc/potential.pdf")
    async def pvc_potential_clients_pdf(
        request: Request,
        session: AsyncSession = Depends(get_session),
        service: DashboardService = Depends(dashboard_service),
        _auth: Response | None = Depends(require_auth),
    ) -> Response:
        return await _export_clients_pdf(
            request,
            session,
            service,
            is_potential_section=True,
            is_pvc_section=True,
        )

    @app.get("/clients/{client_id}", response_class=HTMLResponse)
    async def client_detail(
        request: Request,
        client_id: int,
        session: AsyncSession = Depends(get_session),
        service: DashboardService = Depends(dashboard_service),
        _auth: Response | None = Depends(require_auth),
        period_kind: str = "current",
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        require_nav(user, "clients")
        await assert_client_access(session, user, client_id)
        client = await service.get_client(client_id)
        if client is None:
            raise HTTPException(status_code=404, detail="Клієнта не знайдено")

        today = date_cls.today()
        period_kind = (
            period_kind if period_kind in CLIENT_SALES_PERIOD_KINDS else "current"
        )
        year = query_int(request, "year", default=today.year) or today.year
        quarter = (
            query_int(request, "quarter", default=(today.month - 1) // 3 + 1)
            or (today.month - 1) // 3 + 1
        )
        brand_id = query_int(request, "brand_id")

        period = resolve_client_sales_period(
            period_kind,
            today=today,
            year=year,
            quarter=quarter,
        )
        sales_rows, sales_total = await service.client_sales_in_period(
            client_id,
            period,
            brand_id=brand_id,
        )
        sales_by_brand = await service.client_sales_by_brand(
            client_id,
            period,
            brand_id=brand_id,
        )
        brands = await service.list_all_brands()
        sales_has_filters = brand_id is not None

        return templates.TemplateResponse(
            request,
            "client_detail.html",
            page_ctx(
                user,
                active_nav="clients",
                clients_subsection="potential" if client.is_potential else "active",
                is_pvc_section=client.is_pvc,
                client=client,
                visit_count=await service.client_visit_count(client_id),
                visit_gallery=await service.client_visit_gallery(client_id),
                period_kind=period_kind,
                year=year,
                quarter=quarter,
                period_label=period.label,
                sales_rows=sales_rows,
                sales_total=sales_total,
                sales_by_brand=sales_by_brand,
                filter_brands=brand_filter_choices(brands),
                selected_brand_id=brand_id,
                sales_has_filters=sales_has_filters,
                client_sales_period_labels=CLIENT_SALES_PERIOD_LABELS,
                client_has_equipment=client_has_equipment(client),
            ),
        )

    @app.get("/clients/{client_id}/visits", response_class=HTMLResponse)
    async def client_visits_history(
        request: Request,
        client_id: int,
        session: AsyncSession = Depends(get_session),
        service: DashboardService = Depends(dashboard_service),
        _auth: Response | None = Depends(require_auth),
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        require_nav(user, "clients")
        await assert_client_access(session, user, client_id)
        client = await service.get_client(client_id)
        if client is None:
            raise HTTPException(status_code=404, detail="Клієнта не знайдено")
        return templates.TemplateResponse(
            request,
            "client_visits.html",
            page_ctx(
                user,
                active_nav="clients",
                client=client,
                visits=await service.list_client_visits(client_id),
            ),
        )

    from web.routes_panel import register_panel_routes
    from web.routes_users import register_user_routes

    register_panel_routes(
        app,
        templates=templates,
        get_session=get_session,
        require_auth=require_auth,
        dashboard_service=dashboard_service,
        settings=settings,
    )
    register_user_routes(
        app,
        templates=templates,
        get_session=get_session,
        require_auth=require_auth,
        dashboard_service=dashboard_service,
    )

    from web.routes_form_api import register_form_api_routes
    from web.routes_settings import register_settings_routes
    from web.routes_visit_tasks import register_visit_task_routes

    register_settings_routes(
        app,
        templates=templates,
        get_session=get_session,
        require_auth=require_auth,
    )
    register_form_api_routes(
        app,
        get_session=get_session,
        require_auth=require_auth,
    )
    register_visit_task_routes(
        app,
        templates=templates,
        get_session=get_session,
        require_auth=require_auth,
    )

    @app.on_event("startup")
    async def load_visit_task_labels() -> None:
        from database.brand_sync import sync_brand_split
        from database.catalog_sync import ensure_catalog

        async with container.session_factory() as session:
            await refresh_visit_task_labels(session)
            await sync_brand_split(session)
            await ensure_catalog(container.engine, session)
            await session.commit()

    return app
