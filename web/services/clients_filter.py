from __future__ import annotations

from dataclasses import dataclass

from database.models import Brand, Client, Stand
from utils.brand_catalog import brand_filter_choices
from web.client_geo import client_city


def merge_ids(single: int | None, many: tuple[int, ...] | list[int] = ()) -> tuple[int, ...]:
    values: list[int] = []
    seen: set[int] = set()
    for item in ((single,) if single is not None else ()) + tuple(many):
        if item in seen:
            continue
        seen.add(item)
        values.append(item)
    return tuple(values)


def merge_texts(single: str | None, many: tuple[str, ...] | list[str] = ()) -> tuple[str, ...]:
    values: list[str] = []
    seen: set[str] = set()
    for item in ((single,) if single else ()) + tuple(many):
        text = str(item).strip()
        if not text or text in seen:
            continue
        seen.add(text)
        values.append(text)
    return tuple(values)


@dataclass(frozen=True)
class ClientFilterOptions:
    regions: list[tuple[int, str]]
    cities: list[str]
    stands: list[tuple[int, str]]


@dataclass(frozen=True)
class SalesFilterOptions(ClientFilterOptions):
    brands: list[tuple[int, str]]


@dataclass(frozen=True)
class ClientFilters:
    manager_id: int | None = None
    region_id: int | None = None
    city: str | None = None
    stand_id: int | None = None
    manager_ids: tuple[int, ...] = ()
    region_ids: tuple[int, ...] = ()
    cities: tuple[str, ...] = ()
    stand_ids: tuple[int, ...] = ()
    is_potential: bool | None = None
    is_pvc: bool | None = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "manager_ids", merge_ids(self.manager_id, self.manager_ids))
        object.__setattr__(self, "region_ids", merge_ids(self.region_id, self.region_ids))
        object.__setattr__(self, "cities", merge_texts(self.city, self.cities))
        object.__setattr__(self, "stand_ids", merge_ids(self.stand_id, self.stand_ids))


@dataclass(frozen=True)
class SalesFilters(ClientFilters):
    brand_id: int | None = None
    brand_ids: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        super().__post_init__()
        object.__setattr__(self, "brand_ids", merge_ids(self.brand_id, self.brand_ids))


def sales_filters_to_client(filters: SalesFilters | None) -> ClientFilters | None:
    if filters is None:
        return None
    return ClientFilters(
        manager_ids=filters.manager_ids,
        region_ids=filters.region_ids,
        cities=filters.cities,
        stand_ids=filters.stand_ids,
        is_potential=filters.is_potential,
        is_pvc=filters.is_pvc,
    )


def sales_filters_active(filters: SalesFilters | None) -> bool:
    if filters is None:
        return False
    return any(
        [
            filters.manager_ids,
            filters.region_ids,
            filters.cities,
            filters.stand_ids,
            filters.brand_ids,
        ]
    )


def _client_stand_ids(client: Client) -> set[int]:
    return {
        link.stand_id
        for link in client.stand_links
        if link.stand_id is not None
    }


def client_matches_filters(client: Client, filters: ClientFilters) -> bool:
    if filters.manager_ids and client.manager_id not in filters.manager_ids:
        return False
    if filters.region_ids and client.region_id not in filters.region_ids:
        return False
    if filters.cities and client_city(client) not in filters.cities:
        return False
    if filters.stand_ids and not (_client_stand_ids(client) & set(filters.stand_ids)):
        return False
    if filters.is_potential is not None and client.is_potential != filters.is_potential:
        return False
    if filters.is_pvc is not None and client.is_pvc != filters.is_pvc:
        return False
    return True


def filter_clients(clients: list[Client], filters: ClientFilters) -> list[Client]:
    return [c for c in clients if client_matches_filters(c, filters)]


def build_client_filter_options(
    clients: list[Client],
    stands: list[Stand],
    *,
    manager_id: int | None = None,
    region_id: int | None = None,
    manager_ids: tuple[int, ...] | list[int] = (),
    region_ids: tuple[int, ...] | list[int] = (),
) -> ClientFilterOptions:
    """Опції для випадаючих списків з урахуванням уже обраних фільтрів."""
    selected_managers = merge_ids(manager_id, manager_ids)
    selected_regions = merge_ids(region_id, region_ids)
    pool = clients
    if selected_managers:
        pool = [c for c in pool if c.manager_id in selected_managers]

    regions: dict[int, str] = {}
    cities: set[str] = set()
    for c in pool:
        if c.region:
            regions[c.region.id] = c.region.name
        if selected_regions and c.region_id not in selected_regions:
            continue
        city = client_city(c)
        if city and city != "—":
            cities.add(city)

    return ClientFilterOptions(
        regions=sorted(regions.items(), key=lambda x: x[1].casefold()),
        cities=sorted(cities, key=str.casefold),
        stands=[(s.id, s.name) for s in stands if s.is_active],
    )


def build_sales_filter_options(
    clients: list[Client],
    stands: list[Stand],
    brands: list[Brand],
    *,
    manager_id: int | None = None,
    region_id: int | None = None,
    manager_ids: tuple[int, ...] | list[int] = (),
    region_ids: tuple[int, ...] | list[int] = (),
) -> SalesFilterOptions:
    base = build_client_filter_options(
        clients,
        stands,
        manager_id=manager_id,
        region_id=region_id,
        manager_ids=manager_ids,
        region_ids=region_ids,
    )
    return SalesFilterOptions(
        regions=base.regions,
        cities=base.cities,
        stands=base.stands,
        brands=brand_filter_choices(brands),
    )
