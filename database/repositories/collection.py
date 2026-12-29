from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from database.models import Article, Collection
from database.repositories.base import BaseRepository


class CollectionRepository(BaseRepository):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    def _detail_options(self):
        return (
            selectinload(Collection.stand),
            selectinload(Collection.brand),
            selectinload(Collection.articles),
        )

    async def list_all(self) -> list[Collection]:
        result = await self._session.execute(
            select(Collection)
            .options(*self._detail_options())
            .order_by(Collection.sort_order, Collection.name)
        )
        return list(result.scalars().unique().all())

    async def list_active(self) -> list[Collection]:
        result = await self._session.execute(
            select(Collection)
            .where(Collection.is_active.is_(True))
            .options(*self._detail_options())
            .order_by(Collection.sort_order, Collection.name)
        )
        return list(result.scalars().unique().all())

    async def get_by_id(self, collection_id: int) -> Collection | None:
        result = await self._session.execute(
            select(Collection)
            .where(Collection.id == collection_id)
            .options(*self._detail_options())
        )
        return result.scalar_one_or_none()

    async def get_by_brand_id(self, brand_id: int) -> Collection | None:
        result = await self._session.execute(
            select(Collection)
            .where(Collection.brand_id == brand_id)
            .options(*self._detail_options())
        )
        return result.scalar_one_or_none()

    async def create(
        self,
        *,
        name: str,
        brand_id: int,
        stand_id: int | None,
        sort_order: int = 0,
    ) -> Collection:
        collection = Collection(
            name=name.strip(),
            brand_id=brand_id,
            stand_id=stand_id,
            sort_order=sort_order,
            is_active=True,
        )
        self._session.add(collection)
        await self._session.flush()
        return collection

    async def rename(self, collection_id: int, name: str) -> Collection | None:
        collection = await self.get_by_id(collection_id)
        if collection is None:
            return None
        collection.name = name.strip()
        await self._session.flush()
        return collection

    async def set_active(self, collection_id: int, is_active: bool) -> Collection | None:
        collection = await self.get_by_id(collection_id)
        if collection is None:
            return None
        collection.is_active = is_active
        await self._session.flush()
        return collection

    async def set_stand(self, collection_id: int, stand_id: int | None) -> Collection | None:
        collection = await self.get_by_id(collection_id)
        if collection is None:
            return None
        collection.stand_id = stand_id
        await self._session.flush()
        return collection


class ArticleRepository(BaseRepository):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    def _detail_options(self):
        return (
            selectinload(Article.collection).selectinload(Collection.stand),
            selectinload(Article.collection).selectinload(Collection.brand),
        )

    async def list_for_collection(
        self,
        collection_id: int,
        *,
        active_only: bool = True,
    ) -> list[Article]:
        stmt = (
            select(Article)
            .where(Article.collection_id == collection_id)
            .order_by(Article.sort_order, Article.code)
        )
        if active_only:
            stmt = stmt.where(Article.is_active.is_(True))
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def list_all(self) -> list[Article]:
        result = await self._session.execute(
            select(Article)
            .options(*self._detail_options())
            .order_by(Article.sort_order, Article.code)
        )
        return list(result.scalars().unique().all())

    async def get_by_id(self, article_id: int) -> Article | None:
        result = await self._session.execute(
            select(Article)
            .where(Article.id == article_id)
            .options(*self._detail_options())
        )
        return result.scalar_one_or_none()

    async def create(self, *, collection_id: int, code: str, sort_order: int = 0) -> Article:
        article = Article(
            collection_id=collection_id,
            code=code.strip(),
            sort_order=sort_order,
            is_active=True,
        )
        self._session.add(article)
        await self._session.flush()
        return article

    async def rename(self, article_id: int, code: str) -> Article | None:
        article = await self.get_by_id(article_id)
        if article is None:
            return None
        article.code = code.strip()
        await self._session.flush()
        return article

    async def set_active(self, article_id: int, is_active: bool) -> Article | None:
        article = await self.get_by_id(article_id)
        if article is None:
            return None
        article.is_active = is_active
        await self._session.flush()
        return article

    async def find_by_code(self, code: str) -> Article | None:
        from utils.catalog import normalize_article_code

        needle = normalize_article_code(code)
        if not needle:
            return None
        articles = await self.list_all()
        for article in articles:
            if not article.is_active:
                continue
            if normalize_article_code(article.code) == needle:
                return article
        return None
