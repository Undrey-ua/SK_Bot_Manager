"""Перевірки першого етапу оптимізації: кеш, візити, PDF, час."""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from database.repositories.visit import VisitLoad, VisitRepository
from utils.perf import log_perf, sql_op_name
from web.services.analytics import AnalyticsService
from web.services.clients_filter import SalesFilters
from web.stands_pdf import _unicode_font_path
from web.ttl_cache import (
    get_cached,
    get_or_load,
    invalidate_prefix,
    invalidate_sales_analytics_cache,
)
from web.routes_panel import _sales_analytics_cache_key
from web.visits_pdf import (
    _visit_row,
    build_visit_detail_pdf,
    build_visits_pdf,
    copy_reserve_for_pdf,
    copy_task_for_pdf,
    copy_visit_for_pdf,
)

KYIV = ZoneInfo("Europe/Kyiv")


def _key(**overrides) -> str:
    params = dict(
        period_kind="month",
        year=2026,
        month=12,
        quarter=4,
        half=2,
        sales_filters=SalesFilters(),
        include_plans=False,
    )
    params.update(overrides)
    return _sales_analytics_cache_key(**params)


def test_cache_key_separates_plans_filters_and_managers():
    plain = _key(include_plans=False)
    with_plans = _key(include_plans=True)
    other_manager = _key(sales_filters=SalesFilters(manager_ids=(7, 8)))
    other_city = _key(sales_filters=SalesFilters(cities=("Львів", "Київ")))
    assert plain != with_plans
    assert plain != other_manager
    assert plain != other_city
    assert plain.startswith("sales-bundle:")


def test_cache_key_city_cannot_collide_with_stand():
    city_with_colon = _key(sales_filters=SalesFilters(cities=("foo:1",)))
    split_fields = _key(sales_filters=SalesFilters(cities=("foo",), stand_ids=(1,)))
    assert city_with_colon != split_fields


def test_sales_cache_invalidation_drops_new_keys():
    from web.ttl_cache import set_cached

    key = _key(include_plans=True)
    set_cached(key, {"total_sales": 1}, ttl=60)
    assert get_cached(key) == {"total_sales": 1}
    invalidate_sales_analytics_cache()
    assert get_cached(key) is None


def test_sql_op_name_keeps_literals_out():
    statement = "SELECT id FROM visits WHERE comment = 'секретний коментар клієнта'"
    name = sql_op_name(statement)
    assert name == "sql.select_visits"
    assert "секрет" not in name
    assert "comment" not in name


def test_log_perf_marks_slow_operations(caplog):
    with caplog.at_level(logging.INFO, logger="sk.perf"):
        log_perf("pdf.visits", 12.5)
        log_perf("http", 450.2, method="GET", path="/visits", status=200)
    text = caplog.text
    assert "op=pdf.visits" in text
    assert "duration_ms=12.5" in text
    assert "slow=1" not in text.split("op=pdf.visits")[1].split("op=http")[0]
    assert "op=http" in text
    assert "duration_ms=450.2" in text
    assert "slow=1" in text
    assert "path=/visits" in text
    assert "секрет" not in text


def _strategies(load: VisitLoad) -> dict[str, tuple]:
    repo = VisitRepository(None)  # type: ignore[arg-type]
    found: dict[str, tuple] = {}
    for opt in repo._list_query(load=load)._with_options:
        path = str(opt.path)
        if "Visit.photos" in path:
            key = "photos"
        elif "Visit.tasks" in path:
            key = "tasks"
        elif "Visit.manager" in path:
            key = "manager"
        elif "Client.region" in path:
            key = "region"
        else:
            continue
        found[key] = opt.context[-1].strategy
    return found


def test_visit_list_and_export_do_not_load_photo_rows():
    selectin = (("lazy", "selectin"),)
    raised = (("lazy", "raise"),)
    for load in (VisitLoad.LIST, VisitLoad.EXPORT):
        strategies = _strategies(load)
        assert strategies["photos"] == raised
        assert strategies["manager"] == selectin
        assert strategies["tasks"] == selectin
        assert strategies["region"] == selectin
    detail = _strategies(VisitLoad.DETAIL)
    assert detail["photos"] == selectin
    assert detail["manager"] == selectin
    assert detail["tasks"] == selectin
    assert detail["region"] == selectin


def test_visit_lists_stay_sorted_by_created_at_desc():
    repo = VisitRepository(None)  # type: ignore[arg-type]
    for load in (VisitLoad.LIST, VisitLoad.EXPORT, VisitLoad.DETAIL):
        sql = str(repo._list_query(load=load))
        assert "created_at" in sql
        assert "DESC" in sql


def _visit(moment: datetime, comment: str, tasks: list[str]):
    return SimpleNamespace(
        created_at=moment,
        visit_type="stand",
        comment=comment,
        manager=SimpleNamespace(name="Іван Петренко"),
        client=SimpleNamespace(
            name="ТТ Центр",
            address="вул. Хрещатик, 1",
            city="Київ",
            comment=None,
            region=SimpleNamespace(name="Київська"),
        ),
        tasks=[SimpleNamespace(task=code) for code in tasks],
    )


def test_pdf_snapshot_keeps_columns_order_and_comments():
    later = _visit(datetime(2026, 12, 2, 9, 0, tzinfo=KYIV), "коментар пізніший", ["install"])
    earlier = _visit(datetime(2026, 12, 1, 9, 0, tzinfo=KYIV), "коментар ранній", [])
    visits = [later, earlier]
    live_rows = [_visit_row(visit, show_manager=True) for visit in visits]
    copied_rows = [_visit_row(copy_visit_for_pdf(visit), show_manager=True) for visit in visits]
    assert copied_rows == live_rows
    assert len(live_rows[0]) == 9
    assert live_rows[0][-1] == "коментар пізніший"
    assert live_rows[1][-1] == "коментар ранній"
    assert "коментар пізніший" in live_rows[0]
    no_manager = _visit_row(copy_visit_for_pdf(later), show_manager=False)
    assert len(no_manager) == 8
    assert "Іван Петренко" not in no_manager


def _pdf_without_file_ids(data: bytes) -> bytes:
    """fpdf кладе в файл поточний час і випадковий /ID. Вміст звіту від цього не залежить."""
    text = data.decode("latin1")
    text = re.sub(r"/CreationDate \(D:[^)]+\)", "/CreationDate (D:FIXED)", text)
    text = re.sub(r"/ID \[<[^>]+><[^>]+>\]", "/ID [<FIXED><FIXED>]", text)
    return text.encode("latin1")


def test_pdf_bytes_match_after_snapshot():
    try:
        _unicode_font_path()
    except FileNotFoundError:
        pytest.skip("немає шрифту для PDF")

    when = datetime(2026, 12, 2, 15, 0, tzinfo=KYIV)
    visits = [
        _visit(datetime(2026, 12, 2, 9, 0, tzinfo=KYIV), "коментар А", ["install"]),
        _visit(datetime(2026, 12, 1, 9, 0, tzinfo=KYIV), "", ["audit"]),
    ]
    task = SimpleNamespace(
        completed_at=datetime(2026, 12, 2, 11, 0, tzinfo=KYIV),
        title="Дзвінок",
        comment="передзвонити",
        assignee=SimpleNamespace(name="Іван Петренко"),
        client=SimpleNamespace(name="ТТ Центр"),
    )
    reserve = SimpleNamespace(
        created_at=datetime(2026, 12, 2, 12, 0, tzinfo=KYIV),
        sold_at=None,
        cancelled_at=None,
        expires_at=datetime(2026, 12, 20, 0, 0, tzinfo=KYIV),
        material="Модуль",
        quantity=12.5,
        manager=SimpleNamespace(name="Іван Петренко"),
        region=SimpleNamespace(name="Київська"),
        client=SimpleNamespace(name="ТТ Центр"),
    )
    kwargs = dict(
        title="Візити за тиждень",
        show_manager=True,
        generated_at=when,
        include_week_extras=True,
    )
    direct = build_visits_pdf(
        visits=visits,
        completed_tasks=[task],
        week_reserves=[reserve],
        **kwargs,
    )
    snapped = build_visits_pdf(
        visits=[copy_visit_for_pdf(visit) for visit in visits],
        completed_tasks=[copy_task_for_pdf(task)],
        week_reserves=[copy_reserve_for_pdf(reserve)],
        **kwargs,
    )
    assert _pdf_without_file_ids(snapped) == _pdf_without_file_ids(direct)
    assert snapped.startswith(b"%PDF")

    detail_direct = build_visit_detail_pdf(
        visit=visits[0],
        show_manager=True,
        generated_at=when,
        photo_bytes=[],
    )
    detail_snapped = build_visit_detail_pdf(
        visit=copy_visit_for_pdf(visits[0]),
        show_manager=True,
        generated_at=when,
        photo_bytes=[],
    )
    assert _pdf_without_file_ids(detail_snapped) == _pdf_without_file_ids(detail_direct)


def test_non_pvc_clients_reuse_loaded_rows_and_keep_manager_field():
    pvc = SimpleNamespace(id=1, name="ПВХ", is_pvc=True, manager_id=4)
    own = SimpleNamespace(id=2, name="Своя", is_pvc=False, manager_id=4)
    other = SimpleNamespace(id=3, name="Чужа", is_pvc=False, manager_id=9)
    service = AnalyticsService(None)  # type: ignore[arg-type]
    service._clients_with_stands = [pvc, other, own]
    visible = asyncio.run(service.list_non_pvc_clients())
    assert [client.name for client in visible] == ["Чужа", "Своя"]
    assert all(client.is_pvc is False for client in visible)
    assert [client.manager_id for client in visible] == [9, 4]


def test_cache_single_flight_and_errors():
    async def _run():
        calls = 0

        async def loader():
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.05)
            return {"n": calls}

        key = "flight-performance-pass"
        invalidate_prefix(key)
        results = await asyncio.gather(
            *(get_or_load(key, loader, ttl=30) for _ in range(5))
        )
        assert calls == 1
        assert results == [{"n": 1}] * 5

        errors = 0

        async def broken():
            nonlocal errors
            errors += 1
            raise RuntimeError("db down")

        err_key = "err-performance-pass"
        invalidate_prefix(err_key)
        with pytest.raises(RuntimeError):
            await get_or_load(err_key, broken, ttl=30)
        assert get_cached(err_key) is None
        with pytest.raises(RuntimeError):
            await get_or_load(err_key, broken, ttl=30)
        assert errors == 2
        assert get_cached(err_key) is None

    asyncio.run(_run())


def test_cache_skips_store_when_invalidated_during_load():
    async def _run():
        key = "sales-bundle:inflight-performance"
        started = asyncio.Event()
        release = asyncio.Event()

        async def loader():
            started.set()
            await release.wait()
            return {"fresh": True}

        invalidate_prefix(key)
        task = asyncio.create_task(get_or_load(key, loader, ttl=30))
        await started.wait()
        invalidate_sales_analytics_cache()
        release.set()
        assert await task == {"fresh": True}
        assert get_cached(key) is None

    asyncio.run(_run())
