"""Налаштування адміністратора."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from fastapi import Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from database.repositories.brand import BrandRepository
from database.repositories.collection import ArticleRepository, CollectionRepository
from database.repositories.compare_category import CompareCategoryRuleRepository
from database.repositories.stand import StandRepository
from utils.catalog import clean_article_code
from web.auth import require_admin
from web.page_context import load_web_user, page_ctx

PERIOD_LABELS = {
    "month": "Місяць",
    "quarter": "Квартал",
    "halfyear": "Півріччя",
    "year": "Рік",
}


def _catalog_redirect(anchor: str | None = None) -> RedirectResponse:
    url = "/admin/settings/stands"
    if anchor:
        url = f"{url}#{anchor}"
    return RedirectResponse(url, status_code=303)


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
        collections = await CollectionRepository(session).list_all()
        by_stand: dict[int, list] = {stand.id: [] for stand in stands}
        unassigned = []
        for collection in collections:
            collection.articles.sort(key=lambda row: (row.sort_order, row.code))
            collection.search_text = " ".join(
                [
                    collection.name,
                    collection.brand.name if collection.brand is not None else "",
                    *[article.code for article in collection.articles],
                ]
            ).lower()
            if collection.stand_id in by_stand:
                by_stand[collection.stand_id].append(collection)
            else:
                unassigned.append(collection)
        catalog_stands = []
        for stand in stands:
            stand_collections = by_stand.get(stand.id, [])
            catalog_stands.append(
                {
                    "id": stand.id,
                    "name": stand.name,
                    "is_active": stand.is_active,
                    "collections": stand_collections,
                    "collection_count": len(stand_collections),
                    "article_count": sum(len(row.articles) for row in stand_collections),
                    "active_article_count": sum(
                        1
                        for collection in stand_collections
                        for article in collection.articles
                        if article.is_active
                    ),
                    "search_text": stand.name.lower(),
                }
            )
        all_articles = [
            article
            for collection in collections
            for article in collection.articles
        ]
        catalog_stats = {
            "stands": len(stands),
            "active_stands": sum(1 for stand in stands if stand.is_active),
            "collections": len(collections),
            "active_collections": sum(1 for row in collections if row.is_active),
            "articles": len(all_articles),
            "active_articles": sum(1 for row in all_articles if row.is_active),
            "inactive": (
                sum(1 for stand in stands if not stand.is_active)
                + sum(1 for row in collections if not row.is_active)
                + sum(1 for row in all_articles if not row.is_active)
            ),
        }
        return templates.TemplateResponse(
            request,
            "settings_stands.html",
            page_ctx(
                user,
                active_nav="settings",
                settings_section="stands",
                stands=stands,
                catalog_stands=catalog_stands,
                unassigned_collections=unassigned,
                catalog_stats=catalog_stats,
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
            stand = await StandRepository(session).create(text, sort_order=len(stands) + 1)
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise HTTPException(status_code=400, detail="Такий стенд вже існує") from None
        return _catalog_redirect(f"stand-{stand.id}")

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
        return _catalog_redirect(f"stand-{stand_id}")

    @app.post("/admin/settings/stands/{stand_id}/rename")
    async def settings_stand_rename(
        stand_id: int,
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
            stand = await StandRepository(session).rename(stand_id, text)
            if stand is None:
                raise HTTPException(status_code=404, detail="Стенд не знайдено")
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise HTTPException(status_code=400, detail="Такий стенд вже існує") from None
        return _catalog_redirect(f"stand-{stand_id}")

    @app.post("/admin/settings/stands/{stand_id}/collections/new")
    async def settings_collection_create(
        stand_id: int,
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
        stand = await StandRepository(session).get_by_id(stand_id)
        if stand is None:
            raise HTTPException(status_code=404, detail="Стенд не знайдено")
        brand_name = f"{stand.name}: {text}"
        brand_repo = BrandRepository(session)
        brand = await brand_repo.get_by_name(brand_name)
        if brand is None:
            brand = await brand_repo.get_by_name(text)
        try:
            if brand is None:
                brand = await brand_repo.create(brand_name)
            existing = await CollectionRepository(session).get_by_brand_id(brand.id)
            if existing is not None:
                raise HTTPException(status_code=400, detail="Така колекція вже існує")
            collections = await CollectionRepository(session).list_all()
            collection = await CollectionRepository(session).create(
                name=text,
                brand_id=brand.id,
                stand_id=stand.id,
                sort_order=len(collections) + 1,
            )
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise HTTPException(status_code=400, detail="Така колекція вже існує") from None
        return _catalog_redirect(f"collection-{collection.id}")

    @app.post("/admin/settings/collections/{collection_id}/rename")
    async def settings_collection_rename(
        collection_id: int,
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
        collection = await CollectionRepository(session).rename(collection_id, text)
        if collection is None:
            raise HTTPException(status_code=404, detail="Колекцію не знайдено")
        await session.commit()
        return _catalog_redirect(f"collection-{collection_id}")

    @app.post("/admin/settings/collections/{collection_id}/toggle")
    async def settings_collection_toggle(
        collection_id: int,
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth=Depends(require_auth),
    ) -> RedirectResponse:
        user = await load_web_user(request, session)
        require_admin(user)
        repo = CollectionRepository(session)
        collection = await repo.get_by_id(collection_id)
        if collection is None:
            raise HTTPException(status_code=404, detail="Колекцію не знайдено")
        new_active = not collection.is_active
        await repo.set_active(collection_id, new_active)
        await BrandRepository(session).set_active(collection.brand_id, new_active)
        await session.commit()
        return _catalog_redirect(f"collection-{collection_id}")

    @app.post("/admin/settings/collections/{collection_id}/articles/new")
    async def settings_article_create(
        collection_id: int,
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth=Depends(require_auth),
        code: str = Form(...),
    ) -> RedirectResponse:
        user = await load_web_user(request, session)
        require_admin(user)
        text = clean_article_code(code)
        if not text:
            raise HTTPException(status_code=400, detail="Артикул не може бути порожнім")
        collection = await CollectionRepository(session).get_by_id(collection_id)
        if collection is None:
            raise HTTPException(status_code=404, detail="Колекцію не знайдено")
        articles = await ArticleRepository(session).list_for_collection(
            collection_id, active_only=False
        )
        try:
            await ArticleRepository(session).create(
                collection_id=collection_id,
                code=text,
                sort_order=len(articles) + 1,
            )
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise HTTPException(status_code=400, detail="Такий артикул уже є в колекції") from None
        return _catalog_redirect(f"collection-{collection_id}")

    @app.post("/admin/settings/articles/{article_id}/rename")
    async def settings_article_rename(
        article_id: int,
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth=Depends(require_auth),
        code: str = Form(...),
    ) -> RedirectResponse:
        user = await load_web_user(request, session)
        require_admin(user)
        text = clean_article_code(code)
        if not text:
            raise HTTPException(status_code=400, detail="Артикул не може бути порожнім")
        try:
            article = await ArticleRepository(session).rename(article_id, text)
            if article is None:
                raise HTTPException(status_code=404, detail="Артикул не знайдено")
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise HTTPException(status_code=400, detail="Такий артикул уже є в колекції") from None
        return _catalog_redirect(f"collection-{article.collection_id}")

    @app.post("/admin/settings/articles/{article_id}/toggle")
    async def settings_article_toggle(
        article_id: int,
        request: Request,
        session: AsyncSession = Depends(get_session),
        _auth=Depends(require_auth),
    ) -> RedirectResponse:
        user = await load_web_user(request, session)
        require_admin(user)
        repo = ArticleRepository(session)
        article = await repo.get_by_id(article_id)
        if article is None:
            raise HTTPException(status_code=404, detail="Артикул не знайдено")
        await repo.set_active(article_id, not article.is_active)
        await session.commit()
        return _catalog_redirect(f"collection-{article.collection_id}")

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
        stands = await StandRepository(session).list_all()
        collections = await CollectionRepository(session).list_all()
        by_stand: dict[int, list] = {stand.id: [] for stand in stands}
        unassigned = []
        for collection in collections:
            collection.articles.sort(key=lambda row: (row.sort_order, row.code))
            collection.search_text = " ".join(
                [
                    collection.name,
                    collection.brand.name if collection.brand is not None else "",
                    *[article.code for article in collection.articles],
                ]
            ).lower()
            if collection.stand_id in by_stand:
                by_stand[collection.stand_id].append(collection)
            else:
                unassigned.append(collection)
        swatch_stands = []
        for stand in stands:
            stand_collections = by_stand.get(stand.id, [])
            if not stand_collections:
                continue
            swatch_stands.append(
                {
                    "id": stand.id,
                    "name": stand.name,
                    "is_active": stand.is_active,
                    "collections": stand_collections,
                    "collection_count": len(stand_collections),
                    "article_count": sum(len(row.articles) for row in stand_collections),
                    "swatch_count": sum(
                        1
                        for row in stand_collections
                        if row.brand is not None and row.brand.for_swatch
                    ),
                    "search_text": stand.name.lower(),
                }
            )
        all_articles = [
            article
            for collection in collections
            for article in collection.articles
        ]
        swatch_stats = {
            "collections": len(collections),
            "enabled": sum(
                1
                for row in collections
                if row.brand is not None and row.brand.for_swatch
            ),
            "articles": len(all_articles),
        }
        return templates.TemplateResponse(
            request,
            "settings_swatches.html",
            page_ctx(
                user,
                active_nav="settings",
                settings_section="swatches",
                swatch_stands=swatch_stands,
                unassigned_collections=unassigned,
                swatch_stats=swatch_stats,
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
        collection = await CollectionRepository(session).get_by_brand_id(brand_id)
        anchor = f"collection-{collection.id}" if collection is not None else ""
        url = "/admin/settings/swatches"
        if anchor:
            url = f"{url}#{anchor}"
        return RedirectResponse(url, status_code=303)