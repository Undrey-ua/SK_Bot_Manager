from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload, selectinload

from database.models import Client, Visit, VisitPhoto, VisitTask
from database.repositories.base import BaseRepository


class VisitLoad(StrEnum):
    """Набори eager loading. Фото рядками тягне лише картка візиту."""

    LIST = "list"
    EXPORT = "export"
    DETAIL = "detail"


class VisitRepository(BaseRepository):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    @staticmethod
    def _relation_options(load: VisitLoad):
        options = [
            selectinload(Visit.manager),
            selectinload(Visit.client).selectinload(Client.region),
            selectinload(Visit.tasks),
        ]
        if load is VisitLoad.DETAIL:
            options.append(selectinload(Visit.photos))
        else:
            # raiseload: звіт і PDF не чіпають Visit.photos і не отримують N+1.
            options.append(raiseload(Visit.photos))
        return options

    def _list_query(
        self,
        *,
        manager_id: int | None = None,
        client_id: int | None = None,
        start_at: datetime | None = None,
        end_at: datetime | None = None,
        visit_type: str | None = None,
        load: VisitLoad = VisitLoad.LIST,
    ):
        stmt = select(Visit).options(*self._relation_options(load))
        if manager_id is not None:
            stmt = stmt.where(Visit.manager_id == manager_id)
        if client_id is not None:
            stmt = stmt.where(Visit.client_id == client_id)
        if start_at is not None:
            stmt = stmt.where(Visit.created_at >= start_at)
        if end_at is not None:
            stmt = stmt.where(Visit.created_at < end_at)
        if visit_type is not None:
            stmt = stmt.where(Visit.visit_type == visit_type)
        return stmt.order_by(Visit.created_at.desc())

    async def _attach_photo_counts(self, visits: list[Visit]) -> None:
        """Один агрегат замість selectinload усіх рядків visit_photos."""
        if not visits:
            return
        ids = [visit.id for visit in visits]
        result = await self._session.execute(
            select(VisitPhoto.visit_id, func.count(VisitPhoto.id))
            .where(VisitPhoto.visit_id.in_(ids))
            .group_by(VisitPhoto.visit_id)
        )
        counts = {visit_id: int(count) for visit_id, count in result.all()}
        for visit in visits:
            visit.photo_count = counts.get(visit.id, 0)

    async def list_recent(
        self,
        *,
        manager_id: int | None = None,
        client_id: int | None = None,
        start_at: datetime | None = None,
        end_at: datetime | None = None,
        visit_type: str | None = None,
        limit: int | None = 50,
        offset: int = 0,
        load: VisitLoad = VisitLoad.LIST,
    ) -> list[Visit]:
        stmt = self._list_query(
            manager_id=manager_id,
            client_id=client_id,
            start_at=start_at,
            end_at=end_at,
            visit_type=visit_type,
            load=load,
        )
        if limit is not None:
            stmt = stmt.limit(limit).offset(offset)
        result = await self._session.execute(stmt)
        visits = list(result.scalars().all())
        if load is VisitLoad.LIST:
            await self._attach_photo_counts(visits)
        return visits

    async def list_by_client(
        self,
        client_id: int,
        *,
        load: VisitLoad = VisitLoad.LIST,
    ) -> list[Visit]:
        result = await self._session.execute(
            self._list_query(client_id=client_id, load=load)
        )
        visits = list(result.scalars().all())
        if load is VisitLoad.LIST:
            await self._attach_photo_counts(visits)
        return visits

    async def count_by_client(self, client_id: int) -> int:
        result = await self._session.execute(
            select(func.count()).select_from(Visit).where(Visit.client_id == client_id)
        )
        return int(result.scalar_one())

    async def count(
        self,
        *,
        manager_id: int | None = None,
        start_at: datetime | None = None,
        end_at: datetime | None = None,
        visit_type: str | None = None,
    ) -> int:
        stmt = select(func.count()).select_from(Visit)
        if manager_id is not None:
            stmt = stmt.where(Visit.manager_id == manager_id)
        if start_at is not None:
            stmt = stmt.where(Visit.created_at >= start_at)
        if end_at is not None:
            stmt = stmt.where(Visit.created_at < end_at)
        if visit_type is not None:
            stmt = stmt.where(Visit.visit_type == visit_type)
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def stats_summary(
        self,
        *,
        start_of_day,
        start_of_week,
        manager_id: int | None = None,
        visit_type: str | None = None,
    ) -> tuple[int, int, int]:
        """total, today, week — один запит до БД."""
        stmt = select(
            func.count(),
            func.count().filter(Visit.created_at >= start_of_day),
            func.count().filter(Visit.created_at >= start_of_week),
        ).select_from(Visit)
        if manager_id is not None:
            stmt = stmt.where(Visit.manager_id == manager_id)
        if visit_type is not None:
            stmt = stmt.where(Visit.visit_type == visit_type)
        result = await self._session.execute(stmt)
        total, today, week = result.one()
        return int(total), int(today), int(week)

    async def count_since(self, since: datetime, *, manager_id: int | None = None) -> int:
        stmt = select(func.count()).select_from(Visit).where(Visit.created_at >= since)
        if manager_id is not None:
            stmt = stmt.where(Visit.manager_id == manager_id)
        result = await self._session.execute(stmt)
        return int(result.scalar_one())

    async def get_by_id(self, visit_id: int) -> Visit | None:
        result = await self._session.execute(
            self._list_query(load=VisitLoad.DETAIL).where(Visit.id == visit_id)
        )
        return result.scalar_one_or_none()

    async def create(
        self,
        manager_id: int,
        client_id: int,
        visit_type: str,
        comment: str | None,
        tasks: list[str],
        photo_urls: list[str],
    ) -> Visit:
        visit = Visit(
            manager_id=manager_id,
            client_id=client_id,
            visit_type=visit_type,
            comment=comment,
        )
        self._session.add(visit)
        await self._session.flush()

        for task in tasks:
            self._session.add(VisitTask(visit_id=visit.id, task=task))

        for url in photo_urls:
            self._session.add(VisitPhoto(visit_id=visit.id, photo_url=url))

        await self._session.flush()
        return visit
