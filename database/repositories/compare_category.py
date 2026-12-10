from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import CompareClientCategoryRule
from database.repositories.base import BaseRepository


DEFAULT_RULES: tuple[tuple[str, str, Decimal, Decimal | None], ...] = (
    ("year", "A", Decimal("500"), None),
    ("year", "B", Decimal("250"), Decimal("499.99")),
    ("halfyear", "A", Decimal("250"), Decimal("499.99")),
    ("halfyear", "B", Decimal("125"), Decimal("249.99")),
    ("quarter", "A", Decimal("125"), Decimal("249.99")),
    ("quarter", "B", Decimal("50"), Decimal("124.99")),
    ("month", "A", Decimal("50"), Decimal("124.99")),
    ("month", "B", Decimal("2"), Decimal("49.99")),
)


class CompareCategoryRuleRepository(BaseRepository):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    async def list_all(self) -> list[CompareClientCategoryRule]:
        result = await self._session.execute(
            select(CompareClientCategoryRule).order_by(
                CompareClientCategoryRule.period_kind,
                CompareClientCategoryRule.category,
            )
        )
        rows = list(result.scalars().all())
        if rows:
            return rows
        for period_kind, category, min_q, max_q in DEFAULT_RULES:
            row = CompareClientCategoryRule(
                period_kind=period_kind,
                category=category,
                min_quantity=min_q,
                max_quantity=max_q,
            )
            self._session.add(row)
            rows.append(row)
        await self._session.flush()
        return rows

    async def replace_rules(
        self,
        rules: list[tuple[str, str, Decimal, Decimal | None]],
    ) -> None:
        existing = {
            (row.period_kind, row.category): row
            for row in await self.list_all()
        }
        for period_kind, category, min_q, max_q in rules:
            key = (period_kind, category)
            row = existing.get(key)
            if row is None:
                self._session.add(
                    CompareClientCategoryRule(
                        period_kind=period_kind,
                        category=category,
                        min_quantity=min_q,
                        max_quantity=max_q,
                    )
                )
            else:
                row.min_quantity = min_q
                row.max_quantity = max_q
        await self._session.flush()