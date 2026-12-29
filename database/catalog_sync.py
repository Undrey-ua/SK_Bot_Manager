"""Схема каталогу і початкове наповнення з асортименту."""

from __future__ import annotations

import logging

from sqlalchemy import delete, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from database.catalog_seed import CATALOG_MERGES, CATALOG_SEED
from database.models import Article, Brand, ClientSwatch, Collection, Sale, Stand
from utils.catalog import clean_article_code

logger = logging.getLogger(__name__)

_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS collections (
        id BIGSERIAL PRIMARY KEY,
        stand_id BIGINT REFERENCES stands(id),
        brand_id BIGINT NOT NULL REFERENCES brands(id),
        name VARCHAR(150) NOT NULL,
        is_active BOOLEAN NOT NULL DEFAULT TRUE,
        sort_order INT NOT NULL DEFAULT 0,
        CONSTRAINT uq_collection_brand UNIQUE (brand_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_collections_stand ON collections(stand_id)",
    "CREATE INDEX IF NOT EXISTS idx_collections_brand ON collections(brand_id)",
    """
    CREATE TABLE IF NOT EXISTS articles (
        id BIGSERIAL PRIMARY KEY,
        collection_id BIGINT NOT NULL REFERENCES collections(id),
        code VARCHAR(120) NOT NULL,
        is_active BOOLEAN NOT NULL DEFAULT TRUE,
        sort_order INT NOT NULL DEFAULT 0,
        CONSTRAINT uq_article_collection_code UNIQUE (collection_id, code)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_articles_collection ON articles(collection_id)",
    "ALTER TABLE sales ADD COLUMN IF NOT EXISTS article_id BIGINT REFERENCES articles(id)",
    "CREATE INDEX IF NOT EXISTS idx_sales_article ON sales(article_id)",
    "ALTER TABLE reserves ADD COLUMN IF NOT EXISTS article_id BIGINT REFERENCES articles(id)",
    "CREATE INDEX IF NOT EXISTS idx_reserves_article ON reserves(article_id)",
)


async def ensure_catalog_schema(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        for stmt in _SCHEMA_STATEMENTS:
            await conn.execute(text(stmt))


async def sync_catalog(session: AsyncSession) -> None:
    stands = {
        stand.name: stand
        for stand in (await session.scalars(select(Stand))).all()
    }
    brands = {
        brand.name: brand
        for brand in (await session.scalars(select(Brand))).all()
    }
    collections = list((await session.scalars(select(Collection))).all())
    by_brand = {row.brand_id: row for row in collections}

    for index, (stand_name, collection_name, brand_name, articles) in enumerate(
        CATALOG_SEED, start=1
    ):
        brand = brands.get(brand_name)
        if brand is None:
            brand = Brand(
                name=brand_name,
                sort_order=index,
                is_active=True,
            )
            session.add(brand)
            await session.flush()
            brands[brand_name] = brand

        stand = stands.get(stand_name) if stand_name else None
        collection = by_brand.get(brand.id)
        if collection is None:
            collection = Collection(
                stand_id=stand.id if stand is not None else None,
                brand_id=brand.id,
                name=collection_name,
                is_active=True,
                sort_order=index,
            )
            session.add(collection)
            await session.flush()
            by_brand[brand.id] = collection
        elif collection.stand_id is None and stand is not None:
            collection.stand_id = stand.id

        existing_codes = {
            clean_article_code(article.code)
            for article in (
                await session.scalars(
                    select(Article).where(Article.collection_id == collection.id)
                )
            ).all()
        }
        for article_index, raw_code in enumerate(articles, start=1):
            code = clean_article_code(raw_code)
            if not code or code in existing_codes:
                continue
            session.add(
                Article(
                    collection_id=collection.id,
                    code=code,
                    is_active=True,
                    sort_order=article_index,
                )
            )
            existing_codes.add(code)

    await _merge_duplicate_collections(session, brands)
    await session.flush()
    logger.info("Catalog synced")


async def _merge_duplicate_collections(
    session: AsyncSession,
    brands: dict[str, Brand],
) -> None:
    collections = {
        row.brand_id: row
        for row in (await session.scalars(select(Collection))).all()
    }
    for source_name, target_name in CATALOG_MERGES:
        source = brands.get(source_name)
        target = brands.get(target_name)
        if source is None or target is None or source.id == target.id:
            continue

        await session.execute(
            update(Sale).where(Sale.brand_id == source.id).values(brand_id=target.id)
        )

        source_swatches = list(
            (
                await session.scalars(
                    select(ClientSwatch).where(ClientSwatch.brand_id == source.id)
                )
            ).all()
        )
        if source_swatches:
            existing = {
                row.client_id
                for row in (
                    await session.scalars(
                        select(ClientSwatch).where(ClientSwatch.brand_id == target.id)
                    )
                ).all()
            }
            for swatch in source_swatches:
                if swatch.client_id not in existing:
                    session.add(
                        ClientSwatch(client_id=swatch.client_id, brand_id=target.id)
                    )
                    existing.add(swatch.client_id)
            await session.execute(
                delete(ClientSwatch).where(ClientSwatch.brand_id == source.id)
            )

        source_collection = collections.get(source.id)
        target_collection = collections.get(target.id)
        if source_collection is not None and target_collection is not None:
            target_codes = {
                clean_article_code(article.code)
                for article in (
                    await session.scalars(
                        select(Article).where(
                            Article.collection_id == target_collection.id
                        )
                    )
                ).all()
            }
            for article in (
                await session.scalars(
                    select(Article).where(
                        Article.collection_id == source_collection.id
                    )
                )
            ).all():
                code = clean_article_code(article.code)
                if code in target_codes:
                    continue
                article.collection_id = target_collection.id
                target_codes.add(code)
            await session.flush()
            leftover = list(
                (
                    await session.scalars(
                        select(Article).where(
                            Article.collection_id == source_collection.id
                        )
                    )
                ).all()
            )
            if not leftover:
                await session.delete(source_collection)
                collections.pop(source.id, None)

        if source.is_active:
            source.is_active = False


async def ensure_catalog(engine: AsyncEngine, session: AsyncSession) -> None:
    await ensure_catalog_schema(engine)
    await sync_catalog(session)
