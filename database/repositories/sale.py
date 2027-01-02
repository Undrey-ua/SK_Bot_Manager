from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import Integer, and_, case, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from database.models import (
    Article,
    Brand,
    Client,
    ClientStand,
    Collection,
    Sale,
    User,
    UserRole,
)
from database.repositories.base import BaseRepository


class SaleRepository(BaseRepository):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    def _detail_options(self):
        return (
            selectinload(Sale.manager).selectinload(User.supervisor),
            selectinload(Sale.client).selectinload(Client.region),
            selectinload(Sale.client)
            .selectinload(Client.stand_links)
            .selectinload(ClientStand.stand),
            selectinload(Sale.brand),
            selectinload(Sale.article)
            .selectinload(Article.collection)
            .selectinload(Collection.stand),
        )

    @staticmethod
    def _credited_manager_id():
        """Кому зараховується продаж: менеджеру зі збуту — його регіональному керівнику."""
        return case(
            (
                and_(
                    User.role == UserRole.SALES_MANAGER.value,
                    User.supervisor_id.is_not(None),
                ),
                User.supervisor_id,
            ),
            else_=Sale.manager_id,
        )

    @staticmethod
    def _manager_scope(manager_id: int):
        """Продажі регіонального менеджера і його менеджерів зі збуту."""
        team = select(User.id).where(
            User.role == UserRole.SALES_MANAGER.value,
            User.supervisor_id == manager_id,
        )
        return or_(Sale.manager_id == manager_id, Sale.manager_id.in_(team))

    @classmethod
    def _manager_scope_any(
        cls,
        manager_id: int | None = None,
        manager_ids: tuple[int, ...] | list[int] | set[int] | None = None,
    ):
        ids: list[int] = []
        seen: set[int] = set()
        for item in ((manager_id,) if manager_id is not None else ()) + tuple(manager_ids or ()):
            if item in seen:
                continue
            seen.add(item)
            ids.append(item)
        if not ids:
            return None
        if len(ids) == 1:
            return cls._manager_scope(ids[0])
        return or_(*(cls._manager_scope(item) for item in ids))

    async def create(
        self,
        *,
        manager_id: int,
        client_id: int,
        brand_id: int,
        quantity: Decimal,
        sold_at: date,
        comment: str | None,
        from_swatch: bool = False,
        article_id: int | None = None,
    ) -> Sale:
        sale = Sale(
            manager_id=manager_id,
            client_id=client_id,
            brand_id=brand_id,
            article_id=article_id,
            quantity=quantity,
            sold_at=sold_at,
            comment=comment,
            from_swatch=from_swatch,
        )
        self._session.add(sale)
        await self._session.flush()
        return sale

    async def first_sale_dates(
        self,
        *,
        manager_id: int | None = None,
        manager_ids: tuple[int, ...] | list[int] | None = None,
    ) -> dict[int, date]:
        stmt = select(Sale.client_id, func.min(Sale.sold_at)).group_by(Sale.client_id)
        scope = self._manager_scope_any(manager_id, manager_ids)
        if scope is not None:
            stmt = stmt.where(scope)
        result = await self._session.execute(stmt)
        return {int(client_id): sold for client_id, sold in result.all()}

    async def list_between(
        self,
        start: date,
        end: date,
        *,
        manager_id: int | None = None,
        manager_ids: tuple[int, ...] | list[int] | None = None,
    ) -> list[Sale]:
        stmt = (
            select(Sale)
            .where(Sale.sold_at >= start, Sale.sold_at < end)
            .options(*self._detail_options())
            .order_by(Sale.sold_at.desc(), Sale.id.desc())
        )
        scope = self._manager_scope_any(manager_id, manager_ids)
        if scope is not None:
            stmt = stmt.where(scope)
        result = await self._session.execute(stmt)
        return list(result.scalars().unique().all())

    async def sum_quantity_between(
        self,
        start: date,
        end: date,
        *,
        manager_id: int | None = None,
        manager_ids: tuple[int, ...] | list[int] | None = None,
    ) -> Decimal:
        stmt = select(func.coalesce(func.sum(Sale.quantity), 0)).where(
            Sale.sold_at >= start,
            Sale.sold_at < end,
        )
        scope = self._manager_scope_any(manager_id, manager_ids)
        if scope is not None:
            stmt = stmt.where(scope)
        result = await self._session.execute(stmt)
        return Decimal(str(result.scalar_one()))

    async def sum_quantity_by_manager_between(
        self,
        start: date,
        end: date,
    ) -> dict[int, Decimal]:
        credited_id = self._credited_manager_id()
        stmt = (
            select(credited_id, func.coalesce(func.sum(Sale.quantity), 0))
            .join(User, User.id == Sale.manager_id)
            .where(Sale.sold_at >= start, Sale.sold_at < end)
            .group_by(credited_id)
        )
        result = await self._session.execute(stmt)
        return {row[0]: Decimal(str(row[1])) for row in result.all()}

    async def sum_quantity_by_month_between(
        self,
        start: date,
        end: date,
        *,
        manager_ids: set[int],
    ) -> dict[tuple[int, int], Decimal]:
        """Сума кв. м по календарних місяцях для тих самих зарахованих менеджерів, що й «Разом»."""
        if not manager_ids:
            return {}
        credited_id = self._credited_manager_id()
        year_col = cast(func.extract("year", Sale.sold_at), Integer)
        month_col = cast(func.extract("month", Sale.sold_at), Integer)
        stmt = (
            select(year_col, month_col, func.coalesce(func.sum(Sale.quantity), 0))
            .join(User, User.id == Sale.manager_id)
            .where(
                Sale.sold_at >= start,
                Sale.sold_at < end,
                credited_id.in_(manager_ids),
            )
            .group_by(year_col, month_col)
        )
        result = await self._session.execute(stmt)
        return {
            (int(row[0]), int(row[1])): Decimal(str(row[2])) for row in result.all()
        }

    async def sum_quantity_by_manager_and_month_between(
        self,
        start: date,
        end: date,
    ) -> dict[tuple[int, int, int], Decimal]:
        """Сума кв. м по зарахованому менеджеру і календарному місяцю."""
        credited_id = self._credited_manager_id()
        year_col = cast(func.extract("year", Sale.sold_at), Integer)
        month_col = cast(func.extract("month", Sale.sold_at), Integer)
        stmt = (
            select(
                credited_id,
                year_col,
                month_col,
                func.coalesce(func.sum(Sale.quantity), 0),
            )
            .join(User, User.id == Sale.manager_id)
            .where(Sale.sold_at >= start, Sale.sold_at < end)
            .group_by(credited_id, year_col, month_col)
        )
        result = await self._session.execute(stmt)
        return {
            (int(row[0]), int(row[1]), int(row[2])): Decimal(str(row[3]))
            for row in result.all()
        }

    async def list_for_client_between(
        self,
        client_id: int,
        start: date,
        end: date,
        *,
        brand_id: int | None = None,
    ) -> list[Sale]:
        stmt = (
            select(Sale)
            .where(
                Sale.client_id == client_id,
                Sale.sold_at >= start,
                Sale.sold_at < end,
            )
            .options(*self._detail_options())
            .order_by(Sale.sold_at.desc(), Sale.id.desc())
        )
        if brand_id is not None:
            stmt = stmt.where(Sale.brand_id == brand_id)
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def get_by_id(self, sale_id: int) -> Sale | None:
        result = await self._session.execute(
            select(Sale).where(Sale.id == sale_id).options(*self._detail_options())
        )
        return result.scalar_one_or_none()

    async def update(
        self,
        sale_id: int,
        *,
        client_id: int,
        brand_id: int,
        quantity: Decimal,
        sold_at: date,
        comment: str | None,
        from_swatch: bool | None = None,
        article_id: int | None = None,
        update_article: bool = False,
    ) -> Sale | None:
        sale = await self.get_by_id(sale_id)
        if sale is None:
            return None
        sale.client_id = client_id
        sale.brand_id = brand_id
        sale.quantity = quantity
        sale.sold_at = sold_at
        sale.comment = comment
        if from_swatch is not None:
            sale.from_swatch = from_swatch
        if update_article:
            sale.article_id = article_id
        await self._session.flush()
        return sale

    async def delete(self, sale_id: int) -> bool:
        sale = await self.get_by_id(sale_id)
        if sale is None:
            return False
        await self._session.delete(sale)
        await self._session.flush()
        return True
