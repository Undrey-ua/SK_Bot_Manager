"""План продажів менеджерів (кв. м / місяць)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from config.team import filter_regional_managers
from database.models import User
from database.repositories.sales_plan import ManagerSalesPlanRepository
from database.repositories.sale import SaleRepository
from database.repositories.user import UserRepository
from web.analytics_periods import (
    DateRange,
    history_period_ranges,
    month_range,
    months_in_range,
)
from web.utils import plan_progress_pct

HISTORY_PERIOD_COUNTS = {
    "month": 12,
    "quarter": 8,
    "halfyear": 6,
    "year": 5,
}


@dataclass(frozen=True)
class SalesPlanProgress:
    manager_id: int
    manager_name: str
    target: Decimal | None
    actual: Decimal
    pct: int
    plan_complete: bool = True


@dataclass(frozen=True)
class PlanHistoryCell:
    actual: Decimal
    target: Decimal | None
    pct: int
    plan_complete: bool = True


@dataclass(frozen=True)
class PlanHistoryRow:
    label: str
    cells: tuple[PlanHistoryCell, ...]
    total: PlanHistoryCell


@dataclass(frozen=True)
class PlanHistory:
    manager_names: tuple[str, ...]
    rows: tuple[PlanHistoryRow, ...]


def _sum_target(
    plan_by_manager_month: dict[tuple[int, int, int], Decimal],
    manager_id: int,
    months: list[DateRange],
) -> tuple[Decimal | None, bool]:
    total = Decimal(0)
    found = 0
    for month in months:
        key = (manager_id, month.start.year, month.start.month)
        target = plan_by_manager_month.get(key)
        if target is None:
            continue
        total += target
        found += 1
    if found == 0:
        return None, False
    return total, found == len(months)


def _sum_actual(
    actual_by_manager_month: dict[tuple[int, int, int], Decimal],
    manager_id: int,
    months: list[DateRange],
) -> Decimal:
    total = Decimal(0)
    for month in months:
        total += actual_by_manager_month.get(
            (manager_id, month.start.year, month.start.month),
            Decimal(0),
        )
    return total


def _total_cell(cells: list[PlanHistoryCell] | list[SalesPlanProgress]) -> PlanHistoryCell:
    actual = sum((cell.actual for cell in cells), Decimal(0))
    targets = [cell.target for cell in cells if cell.target is not None]
    target = sum(targets, Decimal(0)) if targets else None
    complete = bool(cells) and all(
        cell.target is not None and cell.plan_complete for cell in cells
    )
    return PlanHistoryCell(
        actual=actual,
        target=target,
        pct=plan_progress_pct(actual, target),
        plan_complete=complete,
    )


class SalesPlanService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._plans = ManagerSalesPlanRepository(session)
        self._sales = SaleRepository(session)
        self._users = UserRepository(session)

    async def actual_for_manager(
        self,
        manager_id: int,
        *,
        year: int,
        month: int,
    ) -> Decimal:
        period = month_range(year, month)
        return await self._sales.sum_quantity_between(
            period.start,
            period.end,
            manager_id=manager_id,
        )

    async def progress_for_manager(
        self,
        manager_id: int,
        manager_name: str,
        *,
        year: int,
        month: int,
    ) -> SalesPlanProgress:
        rows = await self.progress_for_range(
            month_range(year, month),
            manager_ids=(manager_id,),
        )
        if rows:
            return rows[0]
        return SalesPlanProgress(
            manager_id=manager_id,
            manager_name=manager_name,
            target=None,
            actual=Decimal(0),
            pct=0,
            plan_complete=False,
        )

    async def progress_for_all_managers(
        self,
        *,
        year: int,
        month: int,
    ) -> list[SalesPlanProgress]:
        return await self.progress_for_range(month_range(year, month))

    async def progress_for_range(
        self,
        period: DateRange,
        *,
        manager_ids: tuple[int, ...] = (),
    ) -> list[SalesPlanProgress]:
        managers = await self._managers(manager_ids)
        if not managers:
            return []

        months = months_in_range(period)
        plan_map, actual_map = await self._load_maps(period)
        rows: list[SalesPlanProgress] = []
        for manager in managers:
            target, complete = _sum_target(plan_map, manager.id, months)
            actual = _sum_actual(actual_map, manager.id, months)
            rows.append(
                SalesPlanProgress(
                    manager_id=manager.id,
                    manager_name=manager.name,
                    target=target,
                    actual=actual,
                    pct=plan_progress_pct(actual, target),
                    plan_complete=complete,
                )
            )
        return rows

    async def history_for_kind(
        self,
        kind: str,
        report_range: DateRange,
        *,
        manager_ids: tuple[int, ...] = (),
    ) -> PlanHistory:
        managers = await self._managers(manager_ids)
        count = HISTORY_PERIOD_COUNTS.get(kind, HISTORY_PERIOD_COUNTS["month"])
        periods = history_period_ranges(kind, report_range, count)
        if not managers or not periods:
            return PlanHistory(manager_names=(), rows=())

        span = DateRange(periods[0].start, periods[-1].end, "")
        plan_map, actual_map = await self._load_maps(span)
        rows: list[PlanHistoryRow] = []
        for period in periods:
            months = months_in_range(period)
            cells: list[PlanHistoryCell] = []
            for manager in managers:
                target, complete = _sum_target(plan_map, manager.id, months)
                actual = _sum_actual(actual_map, manager.id, months)
                cells.append(
                    PlanHistoryCell(
                        actual=actual,
                        target=target,
                        pct=plan_progress_pct(actual, target),
                        plan_complete=complete,
                    )
                )
            total = _total_cell(cells)
            if total.target is None:
                continue
            rows.append(
                PlanHistoryRow(
                    label=period.label,
                    cells=tuple(cells),
                    total=total,
                )
            )
        return PlanHistory(
            manager_names=tuple(manager.name for manager in managers),
            rows=tuple(rows),
        )

    async def plans_map_for_period(
        self,
        *,
        year: int,
        month: int,
    ) -> dict[int, Decimal]:
        plans = await self._plans.list_for_period(year=year, month=month)
        return {p.manager_id: p.target_sqm for p in plans}

    async def save_plans(
        self,
        *,
        year: int,
        month: int,
        values: dict[int, Decimal],
        created_by_id: int,
    ) -> None:
        for manager_id, target in values.items():
            if target <= 0:
                continue
            await self._plans.upsert(
                manager_id=manager_id,
                year=year,
                month=month,
                target_sqm=target,
                created_by_id=created_by_id,
            )

    async def regional_managers(self) -> list[User]:
        return filter_regional_managers(await self._users.list_all())

    async def _managers(self, manager_ids: tuple[int, ...]) -> list[User]:
        managers = await self.regional_managers()
        if manager_ids:
            allowed = set(manager_ids)
            managers = [manager for manager in managers if manager.id in allowed]
        return managers

    async def _load_maps(
        self,
        period: DateRange,
    ) -> tuple[
        dict[tuple[int, int, int], Decimal],
        dict[tuple[int, int, int], Decimal],
    ]:
        plans = await self._plans.list_between(period.start, period.end)
        plan_map = {
            (plan.manager_id, plan.year, plan.month): plan.target_sqm for plan in plans
        }
        actual_map = await self._sales.sum_quantity_by_manager_and_month_between(
            period.start,
            period.end,
        )
        return plan_map, actual_map
