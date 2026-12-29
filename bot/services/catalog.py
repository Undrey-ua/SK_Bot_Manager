from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from bot.utils.client_brands import brands_for_client
from database.models import Article, Brand, Client, Collection
from database.repositories.brand import BrandRepository
from database.repositories.collection import ArticleRepository, CollectionRepository
from utils.catalog import candidate_matches_article, extract_article_candidates


class CatalogService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._collections = CollectionRepository(session)
        self._articles = ArticleRepository(session)
        self._brands = BrandRepository(session)

    async def list_collections(self) -> list[Collection]:
        return await self._collections.list_all()

    async def get_collection(self, collection_id: int) -> Collection | None:
        return await self._collections.get_by_id(collection_id)

    async def get_collection_by_brand(self, brand_id: int) -> Collection | None:
        return await self._collections.get_by_brand_id(brand_id)

    async def get_article(self, article_id: int) -> Article | None:
        return await self._articles.get_by_id(article_id)

    async def articles_for_collection(
        self,
        collection_id: int,
        *,
        active_only: bool = True,
    ) -> list[Article]:
        return await self._articles.list_for_collection(
            collection_id, active_only=active_only
        )

    async def collections_for_client(self, client: Client) -> list[Collection]:
        brands = await self._brands.list_active()
        matched = brands_for_client(client, brands)
        collections = await self._collections.list_active()
        by_brand = {row.brand_id: row for row in collections}
        result: list[Collection] = []
        seen: set[int] = set()
        for brand in matched:
            collection = by_brand.get(brand.id)
            if collection is None or collection.id in seen:
                continue
            seen.add(collection.id)
            result.append(collection)
        return result

    async def resolve_sale_choice(
        self,
        *,
        collection_id: int | None,
        brand_id: int | None,
        article_id: int | None,
    ) -> tuple[Brand, Collection | None, Article | None]:
        collection = None
        if collection_id is not None:
            collection = await self.get_collection(collection_id)
        elif brand_id is not None:
            collection = await self.get_collection_by_brand(brand_id)

        brand = None
        if collection is not None:
            brand = collection.brand
        elif brand_id is not None:
            brand = await self._brands.get_by_id(brand_id)
        if brand is None:
            raise ValueError("Колекцію не знайдено")

        article = None
        articles = []
        if collection is not None:
            articles = [
                row
                for row in collection.articles
                if row.is_active
            ]
        if articles:
            if article_id is None:
                raise ValueError("Оберіть артикул")
            article = await self.get_article(article_id)
            if (
                article is None
                or not article.is_active
                or article.collection_id != collection.id
            ):
                raise ValueError("Невірний артикул")
        elif article_id is not None:
            article = await self.get_article(article_id)
            if article is None or (
                collection is not None and article.collection_id != collection.id
            ):
                raise ValueError("Невірний артикул")
        return brand, collection, article

    async def match_article_from_material(self, material: str) -> Article | None:
        articles = [
            article
            for article in await self._articles.list_all()
            if article.is_active
        ]
        for candidate in extract_article_candidates(material):
            hits = [
                article
                for article in articles
                if candidate_matches_article(candidate, article.code)
            ]
            unique = {article.id: article for article in hits}
            if len(unique) == 1:
                return next(iter(unique.values()))
        return None
