from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from database.models import (
    Client,
    ClientStand,
    ClientSwatch,
    CompareClientCategoryRule,
    Sale,
    Stand,
    User,
    UserRole,
)
from database.repositories.collection import CollectionRepository
from database.repositories.sale import SaleRepository
from database.repositories.user import UserRepository
from web.analytics_periods import (
    DateRange,
    completed_months_range,
    months_in_range,
    rolling_months_range,
)
from web.client_geo import client_city, client_oblast, client_legal_name
from web.services.clients_filter import (
    ClientFilters,
    SalesFilters,
    client_matches_filters,
    filter_clients,
    sales_filters_to_client,
)

from bot.utils.roles import credited_manager
from config.team import filter_regional_managers
from utils.brand_catalog import build_brand_compare_lines, trade_mark_label
from utils.stand_brand_match import matrix_col_key_from_name, stand_matches_brand
from web.services.client_activity_category import (
    ActivitySegmentCounts,
    category_for_quantity,
    count_segments,
    group_client_ids_by_category,
)


@dataclass
class AggRow:
    label: str
    value: Decimal
    extra: str = ""


@dataclass
class ArticleSalesRow:
    stand: str
    collection: str
    article: str
    quantity: Decimal


@dataclass
class StandReportRow:
    """Рядок звіту по стендах (як SK_Account: менеджер/місто/область × марка)."""

    count: int
    manager: str | None = None
    stand: str | None = None
    city: str | None = None
    oblast: str | None = None


@dataclass
class CategoryClientRow:
    client_id: int
    name: str
    legal_name: str
    city: str
    oblast: str
    manager: str
    quantity: Decimal
    category: str


@dataclass
class StandClientDetailRow:
    client_id: int
    name: str
    legal_name: str
    address: str
    city: str
    oblast: str
    manager: str
    stand_lines: list[tuple[str, int]]


@dataclass
class CompareRow:
    label: str
    current: Decimal
    previous: Decimal
    detail: bool = False
    grouped: bool = False
    category: str | None = None

    @property
    def delta(self) -> Decimal:
        return self.current - self.previous

    @property
    def pct(self) -> float | None:
        if self.previous == 0:
            return None
        return float(self.delta / self.previous * 100)


@dataclass(frozen=True)
class ActivityPeriodSnapshot:
    label: str
    total_tt: int
    worked_tt: int
    total_stands: int
    worked_stands: int

    @property
    def conversion_tt_pct(self) -> float:
        if self.total_tt <= 0:
            return 0.0
        return self.worked_tt / self.total_tt * 100

    @property
    def conversion_stands_pct(self) -> float:
        if self.total_stands <= 0:
            return 0.0
        return self.worked_stands / self.total_stands * 100


@dataclass(frozen=True)
class CompareActivityDetail:
    base: ActivityPeriodSnapshot
    report: ActivityPeriodSnapshot


@dataclass
class SplitRow:
    left: str
    middle: str
    value: Decimal


@dataclass
class MatrixColumn:
    key: str
    label: str
    total_points: int
    worked_points: int

    @property
    def pct(self) -> int:
        if self.total_points <= 0:
            return 0
        return int(round(self.worked_points / self.total_points * 100))

    @property
    def failed_points(self) -> int:
        return max(0, self.total_points - self.worked_points)


@dataclass
class MatrixCell:
    """Клітинка матриці продажів: продаж / стенд без продажу / стенду немає."""

    kind: Literal["sale", "no_sale", "na"]
    quantity: Decimal | None = None


@dataclass(frozen=True)
class InactiveStandRow:
    period_label: str
    stand_name: str
    client_label: str
    client_id: int
    manager_name: str
    region_name: str
    city: str
    oblast: str
    placement_count: int


class AnalyticsService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._sales = SaleRepository(session)
        self._users = UserRepository(session)
        self._sales_cache: dict[tuple, list[Sale]] = {}
        self._clients_with_stands: list[Client] | None = None
        self._stand_names: dict[int, str] | None = None
        self._stand_col_match_cache: dict[tuple[str, str], list[str]] = {}

    @staticmethod
    def _sales_cache_key(
        date_range: DateRange,
        filters: SalesFilters | None,
    ) -> tuple:
        filter_key = ()
        if filters is not None:
            filter_key = (
                filters.manager_ids,
                filters.region_ids,
                filters.cities,
                filters.stand_ids,
                filters.brand_ids,
            )
        return (date_range.start, date_range.end, filter_key)

    async def _cached_stand_names(self) -> dict[int, str]:
        if self._stand_names is None:
            self._stand_names = await self._stand_names_by_id()
        return self._stand_names

    async def list_managers(self) -> list[User]:
        users = await self._users.list_all()
        return filter_regional_managers(users)

    async def _stand_names_by_id(self) -> dict[int, str]:
        result = await self._session.execute(select(Stand))
        return {s.id: s.name for s in result.scalars().all()}

    @staticmethod
    def _needs_sale_post_filter(filters: SalesFilters) -> bool:
        return any(
            [
                filters.region_ids,
                filters.cities,
                filters.stand_ids,
                filters.brand_ids,
            ]
        )

    def _sale_matches(
        self,
        sale: Sale,
        filters: SalesFilters,
        stand_names: dict[int, str],
    ) -> bool:
        if filters.brand_ids and sale.brand_id not in filters.brand_ids:
            return False
        client = sale.client
        if client is None:
            return False
        client_filter = ClientFilters(
            manager_ids=filters.manager_ids,
            region_ids=filters.region_ids,
            cities=filters.cities,
        )
        if not client_matches_filters(client, client_filter):
            return False
        if filters.stand_ids:
            client_stand_ids = {
                link.stand_id for link in client.stand_links if link.stand_id is not None
            }
            brand_name = sale.brand.name if sale.brand else ""
            matched = False
            for stand_id in filters.stand_ids:
                if stand_id not in client_stand_ids:
                    continue
                stand_name = stand_names.get(stand_id, "")
                if stand_name and self._stand_key_matches_matrix_col(stand_name, brand_name):
                    matched = True
                    break
            if not matched:
                return False
        return True

    async def _sales_in_range(
        self,
        date_range: DateRange,
        filters: SalesFilters | None = None,
    ) -> list[Sale]:
        cache_key = self._sales_cache_key(date_range, filters)
        if cache_key in self._sales_cache:
            return self._sales_cache[cache_key]

        manager_ids = filters.manager_ids if filters else ()
        sales = await self._sales.list_between(
            date_range.start,
            date_range.end,
            manager_ids=manager_ids or None,
        )
        if filters is not None and self._needs_sale_post_filter(filters):
            stand_names = (
                await self._cached_stand_names()
                if filters.stand_ids
                else {}
            )
            sales = [s for s in sales if self._sale_matches(s, filters, stand_names)]

        self._sales_cache[cache_key] = sales
        return sales

    @staticmethod
    def _stand_stats_sales(sales: list[Sale]) -> list[Sale]:
        """Продажі зі свотчів не враховуються в матриці та конверсії стендів."""
        return [s for s in sales if not s.from_swatch]

    async def sales_total(
        self,
        date_range: DateRange,
        filters: SalesFilters | None = None,
    ) -> Decimal:
        if filters is None or not self._needs_sale_post_filter(filters):
            return await self._sales.sum_quantity_between(
                date_range.start,
                date_range.end,
                manager_ids=filters.manager_ids if filters else None,
            )
        sales = await self._sales_in_range(date_range, filters)
        return sum((s.quantity for s in sales if s.quantity), Decimal(0))

    async def sales_ledger(
        self,
        date_range: DateRange,
        filters: SalesFilters | None = None,
        *,
        limit: int = 500,
    ) -> list[Sale]:
        sales = await self._sales_in_range(date_range, filters)
        sales.sort(key=lambda s: (s.created_at, s.id), reverse=True)
        return sales[:limit]

    async def sales_by_manager(
        self,
        date_range: DateRange,
        filters: SalesFilters | None = None,
    ) -> list[AggRow]:
        sales = await self._sales_in_range(date_range, filters)
        totals: dict[str, Decimal] = defaultdict(Decimal)
        for s in sales:
            owner = credited_manager(s.manager)
            label = owner.name if owner is not None else "—"
            totals[label] += s.quantity
        return [
            AggRow(label=k, value=v)
            for k, v in sorted(totals.items(), key=lambda x: x[1], reverse=True)
        ]

    async def sales_by_brand(
        self,
        date_range: DateRange,
        filters: SalesFilters | None = None,
    ) -> list[AggRow]:
        sales = await self._sales_in_range(date_range, filters)
        totals: dict[str, Decimal] = defaultdict(Decimal)
        for s in sales:
            totals[self._brand_label(s.brand.name)] += s.quantity
        return [
            AggRow(label=k, value=v)
            for k, v in sorted(totals.items(), key=lambda x: x[1], reverse=True)
        ]

    async def sales_by_client(
        self,
        date_range: DateRange,
        filters: SalesFilters | None = None,
    ) -> list[AggRow]:
        sales = await self._sales_in_range(date_range, filters)
        totals: dict[int, Decimal] = defaultdict(Decimal)
        names: dict[int, str] = {}
        legal_names: dict[int, str] = {}
        for s in sales:
            totals[s.client_id] += s.quantity
            names[s.client_id] = s.client.name
            legal_names[s.client_id] = client_legal_name(s.client)
        return [
            AggRow(
                label=names[cid],
                extra=legal_names.get(cid, ""),
                value=v,
            )
            for cid, v in sorted(
                totals.items(),
                key=lambda x: x[1],
                reverse=True,
            )
        ]

    async def sales_by_oblast(
        self,
        date_range: DateRange,
        filters: SalesFilters | None = None,
    ) -> list[AggRow]:
        sales = await self._sales_in_range(date_range, filters)
        totals: dict[str, Decimal] = defaultdict(Decimal)
        for s in sales:
            totals[client_oblast(s.client)] += s.quantity
        return [
            AggRow(label=k, value=v)
            for k, v in sorted(totals.items(), key=lambda x: x[1], reverse=True)
        ]

    async def brands_by_city(
        self,
        date_range: DateRange,
        filters: SalesFilters | None = None,
    ) -> list[AggRow]:
        sales = await self._sales_in_range(date_range, filters)
        totals: dict[str, Decimal] = defaultdict(Decimal)
        for s in sales:
            key = f"{client_city(s.client)} · {self._brand_label(s.brand.name)}"
            totals[key] += s.quantity
        return [
            AggRow(label=k, value=v)
            for k, v in sorted(totals.items(), key=lambda x: x[1], reverse=True)
        ]

    async def brands_by_city_split(
        self,
        date_range: DateRange,
        filters: SalesFilters | None = None,
    ) -> list[SplitRow]:
        sales = await self._sales_in_range(date_range, filters)
        totals: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
        for s in sales:
            totals[(client_city(s.client), self._brand_label(s.brand.name))] += s.quantity
        return [
            SplitRow(left=city, middle=brand, value=value)
            for (city, brand), value in sorted(totals.items(), key=lambda x: x[1], reverse=True)
        ]

    async def brands_by_oblast(
        self,
        date_range: DateRange,
        filters: SalesFilters | None = None,
    ) -> list[AggRow]:
        sales = await self._sales_in_range(date_range, filters)
        totals: dict[str, Decimal] = defaultdict(Decimal)
        for s in sales:
            key = f"{client_oblast(s.client)} · {self._brand_label(s.brand.name)}"
            totals[key] += s.quantity
        return [
            AggRow(label=k, value=v)
            for k, v in sorted(totals.items(), key=lambda x: x[1], reverse=True)
        ]

    async def brands_by_oblast_split(
        self,
        date_range: DateRange,
        filters: SalesFilters | None = None,
    ) -> list[SplitRow]:
        sales = await self._sales_in_range(date_range, filters)
        totals: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
        for s in sales:
            totals[(client_oblast(s.client), self._brand_label(s.brand.name))] += s.quantity
        return [
            SplitRow(left=oblast, middle=brand, value=value)
            for (oblast, brand), value in sorted(totals.items(), key=lambda x: x[1], reverse=True)
        ]

    async def sales_matrix(
        self,
        date_range: DateRange,
        filters: SalesFilters | None = None,
        *,
        top_brands: int = 12,
    ) -> tuple[list[str], list[dict[str, object]]]:
        sales = await self._sales_in_range(date_range, filters)

        # Brand totals to pick top N columns
        brand_totals: dict[str, Decimal] = defaultdict(Decimal)
        client_totals: dict[str, Decimal] = defaultdict(Decimal)
        cell: dict[tuple[str, str], Decimal] = defaultdict(Decimal)

        for s in sales:
            brand = self._brand_label(s.brand.name)
            client = s.client.name
            brand_totals[brand] += s.quantity
            client_totals[client] += s.quantity
            cell[(client, brand)] += s.quantity

        brands_sorted = [b for b, _ in sorted(brand_totals.items(), key=lambda x: x[1], reverse=True)]
        brands_main = brands_sorted[:top_brands]
        has_other = len(brands_sorted) > top_brands
        if has_other:
            brands = brands_main + ["Інше"]
        else:
            brands = brands_main

        clients_sorted = [c for c, _ in sorted(client_totals.items(), key=lambda x: x[1], reverse=True)]
        rows: list[dict[str, object]] = []
        for client in clients_sorted:
            row: dict[str, object] = {"client": client, "total": client_totals[client]}
            other_sum = Decimal(0)
            for brand in brands_main:
                q = cell.get((client, brand), Decimal(0))
                row[brand] = q
            if has_other:
                for brand in brands_sorted[top_brands:]:
                    other_sum += cell.get((client, brand), Decimal(0))
                row["Інше"] = other_sum
            rows.append(row)

        return brands, rows

    async def sales_matrix_from_stands(
        self,
        date_range: DateRange,
        filters: SalesFilters | None = None,
    ) -> tuple[list[MatrixColumn], list[dict[str, object]]]:
        """
        Matrix like SK_Account:
        - columns are stands (placements) from client_stands for the selected manager (or all)
        - header meta shows: total points / worked points / %
        - cell value is sold quantity for brands matching the stand column
        """
        clients = await self._all_clients_with_stands()
        client_filters = sales_filters_to_client(filters)
        if client_filters is not None:
            clients = filter_clients(clients, client_filters)

        sales = await self._sales_in_range(date_range, filters)
        sales = self._stand_stats_sales(sales)

        # sales by client & normalized matrix column key
        sales_by_client_col: dict[tuple[int, str], Decimal] = defaultdict(Decimal)
        col_keys_set: set[str] = set()
        for s in sales:
            if s.quantity is None or s.quantity <= 0:
                continue
            col = self._sales_matrix_col_key_from_brand(s.brand.name)
            sales_by_client_col[(s.client_id, col)] += s.quantity
            col_keys_set.add(col)

        # placements (стенди з карток клієнтів)
        placements: list[tuple[int, str]] = []
        for c in clients:
            for link in c.stand_links:
                stand: Stand | None = link.stand
                if stand is None or not stand.is_active:
                    continue
                placements.append((c.id, stand.name))
                col_keys_set.add(self._sales_matrix_col_key_from_brand(stand.name))

        col_keys_all = sorted(col_keys_set, key=lambda x: x.lower())

        # Стовпці матриці: усі марки з продажами за період (+ стенди з карток для «0»/«·»)
        col_keys_visible = sorted(
            {col for (_, col), qty in sales_by_client_col.items() if qty > 0},
            key=lambda x: x.lower(),
        )

        total_points: dict[str, int] = defaultdict(int)
        worked_points: dict[str, int] = defaultdict(int)
        for client_id, stand_name in placements:
            matching_cols = self._matching_matrix_cols_cached(stand_name, col_keys_all)
            for col in matching_cols:
                total_points[col] += 1
                if sales_by_client_col.get((client_id, col), Decimal(0)) > 0:
                    worked_points[col] += 1

        # Продаж без стенду в картці теж зараховуємо в «спрацювало» (як у клітинках матриці)
        for col in col_keys_visible:
            sold_tt = {
                cid
                for (cid, c), qty in sales_by_client_col.items()
                if c == col and qty > 0
            }
            if len(sold_tt) > worked_points[col]:
                worked_points[col] = len(sold_tt)
            if total_points[col] < worked_points[col]:
                total_points[col] = worked_points[col]

        columns: list[MatrixColumn] = [
            MatrixColumn(
                key=col,
                label=col,
                total_points=total_points.get(col, 0),
                worked_points=worked_points.get(col, 0),
            )
            for col in col_keys_visible
        ]

        clients_by_id = {c.id: c for c in clients}
        base_names = {c.id: c.name for c in clients}
        name_counts = Counter(base_names.values())

        def matrix_client_label(cid: int) -> str:
            c = clients_by_id.get(cid)
            name = base_names.get(cid, f"#{cid}")
            if name_counts[name] <= 1:
                return name
            if c and c.region and c.region.name:
                return f"{name} · {c.region.name}"
            return f"{name} (#{cid})"

        clients_with_sales: set[int] = {
            s.client_id
            for s in sales
            if s.quantity is not None and s.quantity > 0
        }

        def client_has_visible_stand(client: Client) -> bool:
            return any(
                self._client_has_stand_for_col(client, col) for col in col_keys_visible
            )

        clients_not_fired: set[int] = {
            c.id
            for c in clients
            if c.id not in clients_with_sales and client_has_visible_stand(c)
        }
        clients_other: set[int] = {
            c.id for c in clients if c.id not in clients_with_sales and c.id not in clients_not_fired
        }

        ordered_clients = sorted(
            clients_with_sales,
            key=lambda cid: (
                -sum(
                    sales_by_client_col.get((cid, col), Decimal(0))
                    for col in col_keys_visible
                ),
                matrix_client_label(cid).lower(),
            ),
        )
        ordered_not_fired = sorted(
            clients_not_fired,
            key=lambda cid: matrix_client_label(cid).lower(),
        )
        ordered_other = sorted(
            clients_other,
            key=lambda cid: matrix_client_label(cid).lower(),
        )

        def build_matrix_row(cid: int) -> dict[str, object]:
            client = clients_by_id.get(cid)
            cells: dict[str, MatrixCell] = {}
            total = Decimal(0)
            for col in col_keys_visible:
                qty = sales_by_client_col.get((cid, col), Decimal(0))
                if qty > 0:
                    cells[col] = MatrixCell(kind="sale", quantity=qty)
                    total += qty
                elif client is not None and self._client_has_stand_for_col(client, col):
                    cells[col] = MatrixCell(kind="no_sale")
                else:
                    cells[col] = MatrixCell(kind="na")
            return {
                "client_id": cid,
                "client": matrix_client_label(cid),
                "legal_name": client_legal_name(client) if client else "",
                "stand_badges": self._client_stand_badge_names(client),
                "cells": cells,
                "total": total,
                "worked": cid in clients_with_sales,
            }

        rows: list[dict[str, object]] = [
            build_matrix_row(cid) for cid in ordered_clients
        ] + [build_matrix_row(cid) for cid in ordered_not_fired] + [
            build_matrix_row(cid) for cid in ordered_other
        ]

        return columns, rows

    @staticmethod
    def _compare_sorted(
        report_map: dict[str, Decimal],
        base_map: dict[str, Decimal],
    ) -> list[CompareRow]:
        labels = set(report_map) | set(base_map)
        rows = [
            CompareRow(
                label=label,
                current=report_map.get(label, Decimal(0)),
                previous=base_map.get(label, Decimal(0)),
            )
            for label in labels
        ]
        return sorted(rows, key=lambda r: (r.current, r.label.lower()), reverse=True)

    def _trend_manager_ids(self, managers: list, filters: SalesFilters | None) -> set[int]:
        if filters is not None and filters.manager_ids:
            managers = [manager for manager in managers if manager.id in filters.manager_ids]
        return {manager.id for manager in managers}

    async def _quantity_by_calendar_month(
        self,
        span: DateRange,
        filters: SalesFilters | None,
        manager_ids: set[int],
    ) -> dict[tuple[int, int], Decimal]:
        if filters is None or not self._needs_sale_post_filter(filters):
            return await self._sales.sum_quantity_by_month_between(
                span.start,
                span.end,
                manager_ids=manager_ids,
            )
        by_month: dict[tuple[int, int], Decimal] = defaultdict(Decimal)
        for sale in await self._sales_in_range(span, filters):
            owner = credited_manager(sale.manager)
            if owner is None or owner.id not in manager_ids or not sale.quantity:
                continue
            by_month[(sale.sold_at.year, sale.sold_at.month)] += sale.quantity
        return by_month

    def _pack_month_totals(
        self,
        ranges: list[DateRange],
        by_month: dict[tuple[int, int], Decimal],
    ) -> list[tuple[DateRange, Decimal]]:
        return [
            (month, by_month.get((month.start.year, month.start.month), Decimal(0)))
            for month in ranges
        ]

    async def monthly_sales_totals(
        self,
        today: date,
        filters: SalesFilters | None = None,
        *,
        months: int = 12,
    ) -> list[tuple[DateRange, Decimal]]:
        """Загальні продажі по повних місяцях: без поточного, ті самі менеджери й фільтри, що й «Разом»."""
        current, _prior = await self.monthly_sales_with_prior_year(
            today, filters, months=months
        )
        return current

    async def monthly_sales_with_prior_year(
        self,
        today: date,
        filters: SalesFilters | None = None,
        *,
        months: int = 12,
    ) -> tuple[list[tuple[DateRange, Decimal]], list[tuple[DateRange, Decimal]]]:
        """Поточні завершені місяці і ті самі місяці рік тому, одним запитом."""
        current_span = completed_months_range(months, today)
        prior_span = DateRange(
            date(current_span.start.year - 1, current_span.start.month, 1),
            date(current_span.end.year - 1, current_span.end.month, 1),
            "рік тому",
        )
        combined = DateRange(prior_span.start, current_span.end, "")
        manager_ids = self._trend_manager_ids(await self.list_managers(), filters)
        by_month = await self._quantity_by_calendar_month(combined, filters, manager_ids)
        return (
            self._pack_month_totals(months_in_range(current_span), by_month),
            self._pack_month_totals(months_in_range(prior_span), by_month),
        )

    async def compare_managers_table(
        self,
        report_range: DateRange,
        base_range: DateRange,
        filters: SalesFilters | None = None,
    ) -> list[CompareRow]:
        managers = await self.list_managers()
        if filters and filters.manager_ids:
            managers = [m for m in managers if m.id in filters.manager_ids]

        if filters is None or not self._needs_sale_post_filter(filters):
            report_totals = await self._sales.sum_quantity_by_manager_between(
                report_range.start,
                report_range.end,
            )
            base_totals = await self._sales.sum_quantity_by_manager_between(
                base_range.start,
                base_range.end,
            )
            rows: list[CompareRow] = []
            total_report = Decimal(0)
            total_base = Decimal(0)
            for manager in managers:
                report_total = report_totals.get(manager.id, Decimal(0))
                base_total = base_totals.get(manager.id, Decimal(0))
                rows.append(
                    CompareRow(
                        label=manager.name,
                        current=report_total,
                        previous=base_total,
                    )
                )
                total_report += report_total
                total_base += base_total
            rows.append(
                CompareRow(label="Разом", current=total_report, previous=total_base)
            )
            return rows

        rows = []
        total_report = Decimal(0)
        total_base = Decimal(0)
        for manager in managers:
            mgr_filter = SalesFilters(
                manager_ids=(manager.id,),
                region_ids=filters.region_ids if filters else (),
                cities=filters.cities if filters else (),
                stand_ids=filters.stand_ids if filters else (),
                brand_ids=filters.brand_ids if filters else (),
            )
            report_total = await self.sales_total(report_range, mgr_filter)
            base_total = await self.sales_total(base_range, mgr_filter)
            rows.append(
                CompareRow(
                    label=manager.name,
                    current=report_total,
                    previous=base_total,
                )
            )
            total_report += report_total
            total_base += base_total

        rows.append(
            CompareRow(label="Разом", current=total_report, previous=total_base)
        )
        return rows

    @staticmethod
    def _count_worked_stands_from_sales(sales: list[Sale]) -> int:
        """
        Унікальні пари (торгова точка, колонка стенду) з продажами за період.
        ADO в 3 різних ТТ → 3; одна ТТ з ADO і BIG → 2.
        Кожна ТТ з продажем дає щонайменше один такий стенд.
        """
        pairs: set[tuple[int, str]] = set()
        for s in sales:
            if s.from_swatch:
                continue
            if s.quantity is None or s.quantity <= 0:
                continue
            col = AnalyticsService._sales_matrix_col_key_from_brand(s.brand.name)
            pairs.add((s.client_id, col))
        return len(pairs)

    async def compare_kpis(
        self,
        report_range: DateRange,
        base_range: DateRange,
        filters: SalesFilters | None = None,
    ) -> list[CompareRow]:
        report_sales = self._stand_stats_sales(
            await self._sales_in_range(report_range, filters)
        )
        base_sales = self._stand_stats_sales(
            await self._sales_in_range(base_range, filters)
        )

        report_shops = len({s.client_id for s in report_sales if s.quantity and s.quantity > 0})
        base_shops = len({s.client_id for s in base_sales if s.quantity and s.quantity > 0})
        report_stands = self._count_worked_stands_from_sales(report_sales)
        base_stands = self._count_worked_stands_from_sales(base_sales)

        return [
            CompareRow(
                label="Кількість торгових точок, що спрацювали",
                current=Decimal(report_shops),
                previous=Decimal(base_shops),
            ),
            CompareRow(
                label="Кількість стендів, що спрацювали",
                current=Decimal(report_stands),
                previous=Decimal(base_stands),
            ),
        ]

    async def _first_sale_by_client(
        self,
        filters: SalesFilters | None,
    ) -> dict[int, date]:
        manager_ids = filters.manager_ids if filters else ()
        return await self._sales.first_sale_dates(manager_ids=manager_ids or None)

    @staticmethod
    def _client_has_equipment(client: Client) -> bool:
        stands = AnalyticsService._count_stand_placements(client)
        swatches = len(getattr(client, "swatch_links", None) or ())
        return stands > 0 or swatches > 0

    @classmethod
    def _client_eligible_for_period(
        cls,
        client: Client,
        period_end: date,
        first_sale: dict[int, date],
    ) -> bool:
        if not cls._client_has_equipment(client):
            return False
        sold = first_sale.get(client.id)
        if sold is None:
            return True
        return sold < period_end

    async def _activity_period_snapshot(
        self,
        date_range: DateRange,
        clients: list[Client],
        first_sale: dict[int, date],
        filters: SalesFilters | None,
    ) -> ActivityPeriodSnapshot:
        period_clients = [
            c
            for c in clients
            if self._client_eligible_for_period(c, date_range.end, first_sale)
        ]
        sales = self._stand_stats_sales(
            await self._sales_in_range(date_range, filters)
        )
        worked_tt = len(
            {s.client_id for s in sales if s.quantity and s.quantity > 0}
        )
        worked_stands = self._count_worked_stands_from_sales(sales)
        total_tt = len(period_clients)
        total_stands = sum(
            self._count_stand_placements(c) for c in period_clients
        )
        return ActivityPeriodSnapshot(
            label=date_range.label,
            total_tt=total_tt,
            worked_tt=worked_tt,
            total_stands=total_stands,
            worked_stands=worked_stands,
        )

    async def compare_activity_detail(
        self,
        report_range: DateRange,
        base_range: DateRange,
        filters: SalesFilters | None = None,
    ) -> CompareActivityDetail:
        clients = await self._clients_for_stands(sales_filters_to_client(filters))
        first_sale = await self._first_sale_by_client(filters)
        return CompareActivityDetail(
            base=await self._activity_period_snapshot(
                base_range, clients, first_sale, filters
            ),
            report=await self._activity_period_snapshot(
                report_range, clients, first_sale, filters
            ),
        )

    async def compare_brands(
        self,
        report_range: DateRange,
        base_range: DateRange,
        filters: SalesFilters | None = None,
    ) -> list[CompareRow]:
        report_sales = await self._sales_in_range(report_range, filters)
        base_sales = await self._sales_in_range(base_range, filters)

        def by_brand(rows: list[Sale]) -> dict[str, Decimal]:
            totals: dict[str, Decimal] = defaultdict(Decimal)
            for r in rows:
                totals[r.brand.name] += r.quantity
            return totals

        return [
            CompareRow(
                label=line.label,
                current=line.current,
                previous=line.previous,
                detail=line.detail,
                grouped=line.grouped,
            )
            for line in build_brand_compare_lines(
                by_brand(report_sales),
                by_brand(base_sales),
            )
        ]

    @staticmethod
    def _sales_totals_by_client(rows: list[Sale]) -> dict[int, Decimal]:
        totals: dict[int, Decimal] = defaultdict(Decimal)
        for r in rows:
            totals[r.client_id] += r.quantity
        return totals

    async def compare_clients(
        self,
        report_range: DateRange,
        base_range: DateRange,
        filters: SalesFilters | None = None,
        *,
        period_kind: str = "month",
        category_rules: list[CompareClientCategoryRule] | None = None,
    ) -> list[CompareRow]:
        report_sales = await self._sales_in_range(report_range, filters)
        base_sales = await self._sales_in_range(base_range, filters)

        report_by_id = self._sales_totals_by_client(report_sales)
        base_by_id = self._sales_totals_by_client(base_sales)

        names: dict[int, str] = {}
        for r in report_sales + base_sales:
            names[r.client_id] = r.client.name

        rows: list[CompareRow] = []
        for client_id, label in names.items():
            current = report_by_id.get(client_id, Decimal(0))
            previous = base_by_id.get(client_id, Decimal(0))
            category = None
            if category_rules is not None:
                category = category_for_quantity(current, period_kind, category_rules)
            rows.append(
                CompareRow(
                    label=label,
                    current=current,
                    previous=previous,
                    category=category,
                )
            )
        return sorted(rows, key=lambda r: (r.current, r.label.lower()), reverse=True)

    async def compare_client_activity(
        self,
        report_range: DateRange,
        base_range: DateRange,
        filters: SalesFilters | None = None,
        *,
        period_kind: str,
        category_rules: list[CompareClientCategoryRule],
    ) -> tuple[ActivitySegmentCounts, ActivitySegmentCounts]:
        client_filters = sales_filters_to_client(filters)
        clients = await self._clients_for_stands(client_filters)
        first_sale = await self._first_sale_by_client(filters)

        report_sales = await self._sales_in_range(report_range, filters)
        base_sales = await self._sales_in_range(base_range, filters)
        report_totals = self._sales_totals_by_client(report_sales)
        base_totals = self._sales_totals_by_client(base_sales)

        base_client_ids = [
            c.id
            for c in clients
            if self._client_eligible_for_period(c, base_range.end, first_sale)
        ]
        report_client_ids = [
            c.id
            for c in clients
            if self._client_eligible_for_period(c, report_range.end, first_sale)
        ]

        report_counts = count_segments(
            report_client_ids, report_totals, period_kind, category_rules
        )
        base_counts = count_segments(
            base_client_ids, base_totals, period_kind, category_rules
        )
        return report_counts, base_counts

    async def compare_category_clients(
        self,
        date_range: DateRange,
        filters: SalesFilters | None,
        *,
        period_kind: str,
        category: str,
        category_rules: list[CompareClientCategoryRule],
    ) -> list[CategoryClientRow]:
        """Торгові точки однієї зони діаграми A/B/C/X за той самий відбір, що й лічильник."""
        client_filters = sales_filters_to_client(filters)
        clients = await self._clients_for_stands(client_filters)
        first_sale = await self._first_sale_by_client(filters)
        totals = self._sales_totals_by_client(
            await self._sales_in_range(date_range, filters)
        )
        eligible_ids = [
            client.id
            for client in clients
            if self._client_eligible_for_period(client, date_range.end, first_sale)
        ]
        wanted = set(
            group_client_ids_by_category(
                eligible_ids, totals, period_kind, category_rules
            )[category]
        )
        rows: list[CategoryClientRow] = []
        for client in clients:
            if client.id not in wanted:
                continue
            rows.append(
                CategoryClientRow(
                    client_id=client.id,
                    name=client.name,
                    legal_name=client_legal_name(client),
                    city=client_city(client),
                    oblast=client_oblast(client),
                    manager=client.manager.name if client.manager else "—",
                    quantity=totals.get(client.id, Decimal(0)),
                    category=category,
                )
            )
        rows.sort(
            key=lambda row: (
                -row.quantity,
                row.name.casefold(),
                row.client_id,
            )
        )
        return rows

    async def _all_clients_with_stands(self) -> list[Client]:
        if self._clients_with_stands is not None:
            return self._clients_with_stands
        result = await self._session.execute(
            select(Client)
            .options(
                selectinload(Client.manager),
                selectinload(Client.region),
                selectinload(Client.stand_links).selectinload(ClientStand.stand),
                selectinload(Client.swatch_links).selectinload(ClientSwatch.brand),
            )
            .order_by(Client.name)
        )
        self._clients_with_stands = list(result.scalars().all())
        return self._clients_with_stands

    async def list_non_pvc_clients(self) -> list[Client]:
        """Той самий набір, що ClientRepository.list_all(is_pvc=False).

        Бере дані з кешу стендів цього запиту, тож розділ стендів не вантажить
        усіх клієнтів другим запитом. Обмеження менеджера лишається на виклику.
        """
        return [
            client
            for client in await self._all_clients_with_stands()
            if client.is_pvc is False
        ]

    async def _clients_for_stands(self, filters: ClientFilters | None = None) -> list[Client]:
        clients = [
            c for c in await self._all_clients_with_stands() if not c.is_potential
        ]
        if filters is not None:
            clients = filter_clients(clients, filters)
        return clients

    @staticmethod
    def _link_quantity(link: ClientStand) -> int:
        qty = getattr(link, "quantity", 1) or 1
        return max(1, int(qty))

    @classmethod
    def _count_stand_placements(
        cls,
        client: Client,
        *,
        stand_id: int | None = None,
        stand_ids: tuple[int, ...] | list[int] = (),
    ) -> int:
        selected = set(stand_ids) if stand_ids else ({stand_id} if stand_id is not None else set())
        total = 0
        for link in client.stand_links:
            stand = link.stand
            if stand is None or not stand.is_active:
                continue
            if selected and link.stand_id not in selected:
                continue
            total += cls._link_quantity(link)
        return total

    @classmethod
    def _iter_stand_placements(
        cls,
        client: Client,
        *,
        stand_id: int | None = None,
        stand_ids: tuple[int, ...] | list[int] = (),
    ):
        selected = set(stand_ids) if stand_ids else ({stand_id} if stand_id is not None else set())
        for link in client.stand_links:
            stand = link.stand
            if stand is None or not stand.is_active:
                continue
            if selected and link.stand_id not in selected:
                continue
            yield stand.name, cls._link_quantity(link)

    # --- Sales matrix helpers ---

    @staticmethod
    def _brand_label(name: str) -> str:
        return trade_mark_label(name)

    @staticmethod
    def _sales_matrix_col_key_from_brand(brand_name: str) -> str:
        return matrix_col_key_from_name(brand_name)

    @staticmethod
    def _stand_key_matches_matrix_col(stand_name: str, col_key: str) -> bool:
        return stand_matches_brand(stand_name, col_key)

    @classmethod
    def _client_stand_badge_names(cls, client: Client | None) -> list[str]:
        if client is None:
            return []
        return [
            link.stand.name
            for link in client.stand_links
            if link.stand is not None and link.stand.is_active
        ]

    @classmethod
    def _client_has_stand_for_col(cls, client: Client, col_key: str) -> bool:
        for link in client.stand_links:
            stand = link.stand
            if stand is None or not stand.is_active:
                continue
            if cls._stand_key_matches_matrix_col(stand.name, col_key):
                return True
        return False

    async def stands_total_by_manager(
        self, filters: ClientFilters | None = None
    ) -> list[StandReportRow]:
        clients = await self._clients_for_stands(filters)
        stand_ids = filters.stand_ids if filters else ()
        counts: dict[str, int] = defaultdict(int)
        for c in clients:
            name = c.manager.name if c.manager else "—"
            counts[name] += self._count_stand_placements(c, stand_ids=stand_ids)
        return [
            StandReportRow(manager=k, count=v)
            for k, v in sorted(counts.items(), key=lambda x: x[1], reverse=True)
        ]

    async def stands_by_manager_and_stand(
        self, filters: ClientFilters | None = None
    ) -> list[StandReportRow]:
        clients = await self._clients_for_stands(filters)
        stand_ids = filters.stand_ids if filters else ()
        counts: dict[tuple[str, str], int] = defaultdict(int)
        for c in clients:
            manager = c.manager.name if c.manager else "—"
            for stand_name, qty in self._iter_stand_placements(c, stand_ids=stand_ids):
                counts[(manager, stand_name)] += qty
        rows = [
            StandReportRow(manager=m, stand=s, count=n)
            for (m, s), n in counts.items()
        ]
        rows.sort(
            key=lambda r: (
                r.manager or "",
                -r.count,
                (r.stand or "").casefold(),
            )
        )
        return rows

    async def stands_totals_by_city(self, filters: ClientFilters | None = None) -> list[AggRow]:
        clients = await self._clients_for_stands(filters)
        stand_ids = filters.stand_ids if filters else ()
        counts: dict[str, int] = defaultdict(int)
        for c in clients:
            counts[client_city(c)] += self._count_stand_placements(c, stand_ids=stand_ids)
        return [
            AggRow(label=k, value=Decimal(v))
            for k, v in sorted(counts.items(), key=lambda x: x[1], reverse=True)
        ]

    async def stands_by_city_and_stand(
        self, filters: ClientFilters | None = None
    ) -> list[StandReportRow]:
        clients = await self._clients_for_stands(filters)
        stand_ids = filters.stand_ids if filters else ()
        counts: dict[tuple[str, str], int] = defaultdict(int)
        for c in clients:
            city = client_city(c)
            for stand_name, qty in self._iter_stand_placements(c, stand_ids=stand_ids):
                counts[(city, stand_name)] += qty
        rows = [
            StandReportRow(city=city, stand=stand, count=n)
            for (city, stand), n in counts.items()
        ]
        rows.sort(
            key=lambda r: (
                r.city or "",
                -r.count,
                (r.stand or "").casefold(),
            )
        )
        return rows

    async def stands_totals_by_oblast(self, filters: ClientFilters | None = None) -> list[AggRow]:
        clients = await self._clients_for_stands(filters)
        stand_ids = filters.stand_ids if filters else ()
        counts: dict[str, int] = defaultdict(int)
        for c in clients:
            counts[client_oblast(c)] += self._count_stand_placements(c, stand_ids=stand_ids)
        return [
            AggRow(label=k, value=Decimal(v))
            for k, v in sorted(counts.items(), key=lambda x: x[1], reverse=True)
        ]

    async def stands_by_oblast_and_stand(
        self, filters: ClientFilters | None = None
    ) -> list[StandReportRow]:
        clients = await self._clients_for_stands(filters)
        stand_ids = filters.stand_ids if filters else ()
        counts: dict[tuple[str, str], int] = defaultdict(int)
        for c in clients:
            oblast = client_oblast(c)
            for stand_name, qty in self._iter_stand_placements(c, stand_ids=stand_ids):
                counts[(oblast, stand_name)] += qty
        rows = [
            StandReportRow(oblast=oblast, stand=stand, count=n)
            for (oblast, stand), n in counts.items()
        ]
        rows.sort(
            key=lambda r: (
                r.oblast or "",
                -r.count,
                (r.stand or "").casefold(),
            )
        )
        return rows

    def _stand_lines_for_client(
        self,
        client: Client,
        *,
        stand_ids: tuple[int, ...] = (),
        stand_name: str | None,
    ) -> list[tuple[str, int]]:
        lines: list[tuple[str, int]] = []
        for name, qty in self._iter_stand_placements(client, stand_ids=stand_ids):
            if stand_name is not None and name != stand_name:
                continue
            lines.append((name, qty))
        return lines

    def _client_matches_stand_bucket(
        self,
        client: Client,
        bucket: str,
        *,
        manager: str | None,
        stand: str | None,
        city: str | None,
        oblast: str | None,
        stand_ids: tuple[int, ...] = (),
    ) -> bool:
        mgr = client.manager.name if client.manager else "—"
        if bucket == "manager_total":
            return manager is not None and mgr == manager
        if bucket == "manager_stand":
            if manager is None or stand is None or mgr != manager:
                return False
            return bool(self._stand_lines_for_client(client, stand_ids=stand_ids, stand_name=stand))
        if bucket == "city_total":
            return city is not None and client_city(client) == city
        if bucket == "city_stand":
            if city is None or stand is None or client_city(client) != city:
                return False
            return bool(self._stand_lines_for_client(client, stand_ids=stand_ids, stand_name=stand))
        if bucket == "oblast_total":
            return oblast is not None and client_oblast(client) == oblast
        if bucket == "oblast_stand":
            if oblast is None or stand is None or client_oblast(client) != oblast:
                return False
            return bool(self._stand_lines_for_client(client, stand_ids=stand_ids, stand_name=stand))
        return False

    async def stands_clients_detail(
        self,
        filters: ClientFilters | None,
        *,
        bucket: str,
        manager: str | None = None,
        stand: str | None = None,
        city: str | None = None,
        oblast: str | None = None,
    ) -> list[StandClientDetailRow]:
        clients = await self._clients_for_stands(filters)
        stand_ids = filters.stand_ids if filters else ()
        rows: list[StandClientDetailRow] = []
        for client in clients:
            if not self._client_matches_stand_bucket(
                client,
                bucket,
                manager=manager,
                stand=stand,
                city=city,
                oblast=oblast,
                stand_ids=stand_ids,
            ):
                continue
            stand_name_filter = stand if bucket.endswith("_stand") else None
            stand_lines = self._stand_lines_for_client(
                client,
                stand_ids=stand_ids,
                stand_name=stand_name_filter,
            )
            if not stand_lines:
                continue
            rows.append(
                StandClientDetailRow(
                    client_id=client.id,
                    name=client.name,
                    legal_name=client_legal_name(client),
                    address=client.address or "—",
                    city=client_city(client),
                    oblast=client_oblast(client),
                    manager=client.manager.name if client.manager else "—",
                    stand_lines=stand_lines,
                )
            )
        rows.sort(
            key=lambda r: (
                r.manager.casefold(),
                r.city.casefold(),
                r.name.casefold(),
            )
        )
        return rows

    @classmethod
    def stands_detail_title(
        cls,
        bucket: str,
        *,
        manager: str | None = None,
        stand: str | None = None,
        city: str | None = None,
        oblast: str | None = None,
    ) -> str:
        if bucket == "manager_total":
            return f"Менеджер: {manager}"
        if bucket == "manager_stand":
            return f"Менеджер: {manager} · Стенд: {stand}"
        if bucket == "city_total":
            return f"Місто: {city}"
        if bucket == "city_stand":
            return f"Місто: {city} · Стенд: {stand}"
        if bucket == "oblast_total":
            return f"Область: {oblast}"
        if bucket == "oblast_stand":
            return f"Область: {oblast} · Стенд: {stand}"
        return "Торгові точки зі стендами"

    @classmethod
    def _matching_matrix_cols(cls, stand_name: str, col_keys: list[str]) -> list[str]:
        return [col for col in col_keys if cls._stand_key_matches_matrix_col(stand_name, col)]

    def _matching_matrix_cols_cached(
        self,
        stand_name: str,
        col_keys: list[str],
    ) -> list[str]:
        cache_key = (stand_name, tuple(col_keys))
        if cache_key not in self._stand_col_match_cache:
            self._stand_col_match_cache[cache_key] = self._matching_matrix_cols(
                stand_name, col_keys
            )
        return self._stand_col_match_cache[cache_key]

    def _active_sale_cols_by_client(
        self,
        sales: list[Sale],
        *,
        since: date | None = None,
    ) -> dict[int, set[str]]:
        by_client: dict[int, set[str]] = defaultdict(set)
        for s in sales:
            if s.from_swatch:
                continue
            if since is not None and s.sold_at < since:
                continue
            if s.quantity is None or s.quantity <= 0:
                continue
            by_client[s.client_id].add(self._sales_matrix_col_key_from_brand(s.brand.name))
        return by_client

    def _placement_has_sales_indexed(
        self,
        client_id: int,
        stand_name: str,
        active_by_client: dict[int, set[str]],
    ) -> bool:
        for col in active_by_client.get(client_id, ()):
            if self._stand_key_matches_matrix_col(stand_name, col):
                return True
        return False

    def _inactive_client_label(self, client: Client, name_counts: Counter[str]) -> str:
        name = client.name
        if name_counts[name] <= 1:
            return name
        if client.region and client.region.name:
            return f"{name} · {client.region.name}"
        return f"{name} (#{client.id})"

    async def stands_not_worked(
        self,
        filters: ClientFilters | None = None,
    ) -> tuple[list[InactiveStandRow], list[InactiveStandRow]]:
        """
        Стенди з карток клієнтів без продажів за останні 3 та 6 місяців (як SK_Account).
        """
        clients = await self._clients_for_stands(filters)
        name_counts = Counter(c.name for c in clients)
        rows3: list[InactiveStandRow] = []
        rows6: list[InactiveStandRow] = []

        period3 = rolling_months_range(3)
        period6 = rolling_months_range(6)
        inactive_sales_filter = (
            SalesFilters(manager_ids=filters.manager_ids) if filters else None
        )
        sales6 = await self._sales_in_range(period6, inactive_sales_filter)
        active6 = self._active_sale_cols_by_client(sales6)
        active3 = self._active_sale_cols_by_client(sales6, since=period3.start)

        for months, bucket, active_index in (
            (3, rows3, active3),
            (6, rows6, active6),
        ):
            period = period3 if months == 3 else period6
            for client in clients:
                manager_name = client.manager.name if client.manager else "—"
                region_name = client.region.name if client.region else "—"
                city = client_city(client)
                oblast = client_oblast(client)
                label = self._inactive_client_label(client, name_counts)
                for link in client.stand_links:
                    stand = link.stand
                    if stand is None or not stand.is_active:
                        continue
                    if filters and filters.stand_ids and link.stand_id not in filters.stand_ids:
                        continue
                    if self._placement_has_sales_indexed(
                        client.id, stand.name, active_index
                    ):
                        continue
                    bucket.append(
                        InactiveStandRow(
                            period_label=period.label,
                            stand_name=stand.name,
                            client_label=label,
                            client_id=client.id,
                            manager_name=manager_name,
                            region_name=region_name,
                            city=city,
                            oblast=oblast,
                            placement_count=1,
                        )
                    )

        def _sort(rows: list[InactiveStandRow]) -> list[InactiveStandRow]:
            return sorted(
                rows,
                key=lambda r: (
                    r.stand_name.casefold(),
                    r.client_label.casefold(),
                    r.manager_name.casefold(),
                ),
            )

        return _sort(rows3), _sort(rows6)

    async def conversion_clients_month(
        self,
        date_range: DateRange,
        manager_id: int | None,
    ) -> list[AggRow]:
        mgr_filter = SalesFilters(manager_id=manager_id) if manager_id else None
        sales = self._stand_stats_sales(
            await self._sales_in_range(date_range, mgr_filter)
        )
        clients_with_sales = {s.client_id for s in sales if s.quantity and s.quantity > 0}
        clients = await self._all_clients_with_stands()
        if manager_id is not None:
            clients = [c for c in clients if c.manager_id == manager_id]

        by_manager: dict[str, tuple[int, int]] = defaultdict(lambda: (0, 0))
        for c in clients:
            mname = c.manager.name if c.manager else "—"
            total, worked = by_manager[mname]
            total += 1
            if c.id in clients_with_sales:
                worked += 1
            by_manager[mname] = (total, worked)

        rows: list[AggRow] = []
        for name, (total, worked) in sorted(by_manager.items()):
            pct = (worked / total * 100) if total else 0
            rows.append(
                AggRow(
                    label=name,
                    value=Decimal(worked),
                    extra=f"{worked}/{total} ({pct:.0f}%)",
                )
            )
        return rows

    async def conversion_stands_month(
        self,
        date_range: DateRange,
        manager_id: int | None,
    ) -> list[AggRow]:
        mgr_filter = SalesFilters(manager_id=manager_id) if manager_id else None
        sales = self._stand_stats_sales(
            await self._sales_in_range(date_range, mgr_filter)
        )
        clients = await self._all_clients_with_stands()
        if manager_id is not None:
            clients = [c for c in clients if c.manager_id == manager_id]

        placements = 0
        worked = 0
        for c in clients:
            for link in c.stand_links:
                placements += 1
                stand_name = link.stand.name
                if any(
                    s.client_id == c.id
                    and s.brand is not None
                    and self._stand_key_matches_matrix_col(stand_name, s.brand.name)
                    for s in sales
                    if s.client_id == c.id
                ):
                    worked += 1

        pct = (worked / placements * 100) if placements else 0
        return [
            AggRow(
                label="Усі менеджери",
                value=Decimal(worked),
                extra=f"{worked}/{placements} ({pct:.0f}%)",
            )
        ]

    async def sales_by_article(
        self,
        date_range: DateRange,
        *,
        manager_id: int | None = None,
        manager_ids: tuple[int, ...] | list[int] | None = None,
        stand_ids: list[int] | None = None,
        client_id: int | None = None,
        client_ids: tuple[int, ...] | list[int] | None = None,
    ) -> list[ArticleSalesRow]:
        sales = await self._sales.list_between(
            date_range.start,
            date_range.end,
            manager_id=manager_id,
            manager_ids=manager_ids,
        )
        collections = await CollectionRepository(self._session).list_all()
        by_brand = {row.brand_id: row for row in collections}
        selected_stands = set(stand_ids or [])
        totals: dict[tuple[str, str, str], Decimal] = defaultdict(Decimal)

        for sale in sales:
            selected_clients = set(client_ids or ())
            if client_id is not None:
                selected_clients.add(client_id)
            if selected_clients and sale.client_id not in selected_clients:
                continue
            collection = None
            article_code = "Без артикула"
            stand_name = "—"
            stand_id = None
            if sale.article is not None and sale.article.collection is not None:
                collection = sale.article.collection
                article_code = sale.article.code
            else:
                collection = by_brand.get(sale.brand_id)
            if collection is not None:
                stand_id = collection.stand_id
                if collection.stand is not None:
                    stand_name = collection.stand.name
                collection_name = collection.name
            else:
                collection_name = (
                    self._brand_label(sale.brand.name) if sale.brand else "—"
                )
            if selected_stands and (stand_id is None or stand_id not in selected_stands):
                continue
            key = (stand_name, collection_name, article_code)
            totals[key] += sale.quantity

        rows = [
            ArticleSalesRow(
                stand=stand,
                collection=collection,
                article=article,
                quantity=qty,
            )
            for (stand, collection, article), qty in totals.items()
        ]
        rows.sort(
            key=lambda row: (
                row.stand.casefold(),
                row.collection.casefold(),
                row.article == "Без артикула",
                row.article.casefold(),
            )
        )
        return rows
