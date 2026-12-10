from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import ModularStockItem, ModularStockMeta
from database.repositories.base import BaseRepository


class ModularStockRepository(BaseRepository):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    async def get_meta(self) -> ModularStockMeta:
        result = await self._session.execute(
            select(ModularStockMeta).where(ModularStockMeta.id == 1)
        )
        meta = result.scalar_one_or_none()
        if meta is None:
            meta = ModularStockMeta(id=1)
            self._session.add(meta)
            await self._session.flush()
        return meta

    async def find_by_articles(
        self, articles_normalized: list[str],
    ) -> dict[str, list[ModularStockItem]]:
        if not articles_normalized:
            return {}
        result = await self._session.execute(
            select(ModularStockItem)
            .where(ModularStockItem.article_normalized.in_(articles_normalized))
            .order_by(ModularStockItem.id.asc())
        )
        grouped: dict[str, list[ModularStockItem]] = {}
        for row in result.scalars().all():
            grouped.setdefault(row.article_normalized, []).append(row)
        return grouped

    async def count_items(self) -> int:
        from sqlalchemy import func

        result = await self._session.execute(
            select(func.count()).select_from(ModularStockItem)
        )
        return int(result.scalar_one() or 0)

    async def replace_all(
        self,
        items: list[ModularStockItem],
        *,
        updated_by_id: int | None,
    ) -> datetime:
        await self._session.execute(delete(ModularStockItem))
        if items:
            self._session.add_all(items)
        meta = await self.get_meta()
        now = datetime.now(timezone.utc)
        meta.updated_at = now
        meta.updated_by_id = updated_by_id
        await self._session.flush()
        return now