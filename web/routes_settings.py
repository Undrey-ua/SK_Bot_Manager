"""Налаштування адміністратора."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from fastapi import Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from database.repositories.brand import BrandRepository
from database.repositories.compare_category import CompareCategoryRuleRepository
from database.repositories.stand import StandRepository
from web.auth import require_admin
from web.page_context import load_web_user, page_ctx

PERIOD_LABELS = {
    "month": "Місяць",
    "quarter": "Квартал",
    "halfyear": "Півріччя",
    "year": "Рік",
}


def _parse_decimal(value: str) -> Decimal | None:
    text = (value or "").strip().replace(",", ".")
    if not text:
        return None
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise HTTPException(status_code=400, detail="Невірне число") from exc


def register_settings_routes(app, *, templates, get_session, require_auth):
    @app.get("/admin/settings")
    async def settings_index(_auth=Depends(require_auth)) -> RedirectResponse:
        return RedirectResponse("/admin/settings/categories", status_code=303)

    @app.get("/admin/settings/categories", response_class=HTMLResponse)
    async def settings_categories_page(
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth=Depends(require_auth),
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        require_admin(user)
        rules = await CompareCategoryRuleRepository(session).list_all()
        saved = request.query_params.get("saved") == "1"
        return templates.TemplateResponse(
            request,
            "settings_categories.html",
            page_ctx(
                user,
                active_nav="settings",
                settings_section="categories",
                rules=rules,
                period_labels=PERIOD_LABELS,
                saved=saved,
            ),
        )

    @app.post("/admin/settings/categories")
    async def settings_categories_save(
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth=Depends(require_auth),
        period_kind: list[str] = Form(...),
        category: list[str] = Form(...),
        min_quantity: list[str] = Form(...),
        max_quantity: list[str] = Form(default=[]),
    ) -> RedirectResponse:
        user = await load_web_user(request, session)
        require_admin(user)
        if not (len(period_kind) == len(category) == len(min_quantity)):
            raise HTTPException(status_code=400, detail="Некоректна форма")

        max_values = list(max_quantity)
        while len(max_values) < len(period_kind):
            max_values.append("")

        parsed: list[tuple[str, str, Decimal, Decimal | None]] = []
        for pk, cat, min_raw, max_raw in zip(
            period_kind, category, min_quantity, max_values, strict=True
        ):
            letter = cat.strip().upper()
            if letter not in {"A", "B"}:
                continue
            parsed.append(
                (
                    pk.strip(),
                    letter,
                    _parse_decimal(min_raw) or Decimal(0),
                    _parse_decimal(max_raw),
                )
            )

        await CompareCategoryRuleRepository(session).replace_rules(parsed)
        await session.commit()
        return RedirectResponse("/admin/settings/categories?saved=1", status_code=303)

    @app.get("/admin/settings/stands", response_class=HTMLResponse)
    async def settings_stands_page(
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth=Depends(require_auth),
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        require_admin(user)
        stands = await StandRepository(session).list_all()
        return templates.TemplateResponse(
            request,
            "settings_stands.html",
            page_ctx(
                user,
                active_nav="settings",
                settings_section="stands",
                stands=stands,
            ),
        )

    @app.post("/admin/settings/stands/new")
    async def settings_stand_create(
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth=Depends(require_auth),
        name: str = Form(...),
    ) -> RedirectResponse:
        user = await load_web_user(request, session)
        require_admin(user)
        text = name.strip()
        if not text:
            raise HTTPException(status_code=400, detail="Назва не може бути порожньою")
        stands = await StandRepository(session).list_all()
        try:
            await StandRepository(session).create(text, sort_order=len(stands) + 1)
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise HTTPException(status_code=400, detail="Такий стенд вже існує") from None
        return RedirectResponse("/admin/settings/stands", status_code=303)

    @app.post("/admin/settings/stands/{stand_id}/toggle")
    async def settings_stand_toggle(
        stand_id: int,
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth=Depends(require_auth),
    ) -> RedirectResponse:
        user = await load_web_user(request, session)
        require_admin(user)
        repo = StandRepository(session)
        stand = await repo.get_by_id(stand_id)
        if stand is None:
            raise HTTPException(status_code=404, detail="Стенд не знайдено")
        await repo.set_active(stand_id, not stand.is_active)
        await session.commit()
        return RedirectResponse("/admin/settings/stands", status_code=303)

    @app.get("/admin/settings/brands", response_class=HTMLResponse)
    async def settings_brands_page(
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth=Depends(require_auth),
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        require_admin(user)
        brands = await BrandRepository(session).list_all()
        return templates.TemplateResponse(
            request,
            "settings_brands.html",
            page_ctx(
                user,
                active_nav="settings",
                settings_section="brands",
                brands=brands,
            ),
        )

    @app.post("/admin/settings/brands/new")
    async def settings_brand_create(
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth=Depends(require_auth),
        name: str = Form(...),
    ) -> RedirectResponse:
        user = await load_web_user(request, session)
        require_admin(user)
        text = name.strip()
        if not text:
            raise HTTPException(status_code=400, detail="Назва не може бути порожньою")
        try:
            await BrandRepository(session).create(text)
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise HTTPException(status_code=400, detail="Така марка вже існує") from None
        return RedirectResponse("/admin/settings/brands", status_code=303)

    @app.post("/admin/settings/brands/{brand_id}/toggle")
    async def settings_brand_toggle(
        brand_id: int,
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth=Depends(require_auth),
    ) -> RedirectResponse:
        user = await load_web_user(request, session)
        require_admin(user)
        repo = BrandRepository(session)
        brand = await repo.get_by_id(brand_id)
        if brand is None:
            raise HTTPException(status_code=404, detail="Марку не знайдено")
        await repo.set_active(brand_id, not brand.is_active)
        await session.commit()
        return RedirectResponse("/admin/settings/brands", status_code=303)

    @app.get("/admin/settings/swatches", response_class=HTMLResponse)
    async def settings_swatches_page(
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth=Depends(require_auth),
    ) -> HTMLResponse:
        user = await load_web_user(request, session)
        require_admin(user)
        brands = await BrandRepository(session).list_all()
        return templates.TemplateResponse(
            request,
            "settings_swatches.html",
            page_ctx(
                user,
                active_nav="settings",
                settings_section="swatches",
                brands=brands,
            ),
        )

    @app.post("/admin/settings/swatches/{brand_id}/toggle")
    async def settings_swatch_toggle(
        brand_id: int,
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth=Depends(require_auth),
    ) -> RedirectResponse:
        user = await load_web_user(request, session)
        require_admin(user)
        repo = BrandRepository(session)
        brand = await repo.get_by_id(brand_id)
        if brand is None:
            raise HTTPException(status_code=404, detail="Марку не знайдено")
        await repo.set_for_swatch(brand_id, not brand.for_swatch)
        await session.commit()
        return RedirectResponse("/admin/settings/swatches", status_code=303)