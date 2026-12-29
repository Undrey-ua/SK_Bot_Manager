from types import SimpleNamespace

from web.services.clients_filter import (
    ClientFilters,
    SalesFilters,
    client_matches_filters,
    sales_filters_active,
)


def _client(*, manager_id=1, region_id=2, city="Львів", stand_ids=(3,)):
    return SimpleNamespace(
        manager_id=manager_id,
        region_id=region_id,
        name="ТТ",
        city=city,
        address="",
        region=SimpleNamespace(name="Львівська"),
        stand_links=[SimpleNamespace(stand_id=stand_id) for stand_id in stand_ids],
        is_potential=False,
        is_pvc=False,
    )


def test_client_filters_accept_several_values():
    filters = ClientFilters(
        manager_ids=(1, 4),
        region_ids=(2, 5),
        cities=("Львів", "Київ"),
        stand_ids=(3, 9),
    )
    assert client_matches_filters(_client(), filters)
    assert not client_matches_filters(_client(manager_id=8), filters)
    assert not client_matches_filters(_client(stand_ids=(7,)), filters)


def test_legacy_single_filters_still_match():
    filters = ClientFilters(manager_id=1, region_id=2, city="Львів", stand_id=3)
    assert filters.manager_ids == (1,)
    assert client_matches_filters(_client(), filters)


def test_sales_filters_active_for_multi_values():
    assert not sales_filters_active(SalesFilters())
    assert sales_filters_active(SalesFilters(stand_ids=(1, 2), brand_ids=(4,)))
