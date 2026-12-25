"""Загрузка базы знаний по технике в БД командой `app.cli import-vehicles`."""

from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import select, text

from app.cli import import_vehicles
from app.core.config import Settings
from app.modules.catalog.models import Engine
from app.modules.vehicles.importer import ImportDataError, TableReport
from app.seed import reset_catalog, seed_catalog
from tests.vehicle_data import archive, engine, link, part, tables


async def load(settings: Settings, content: bytes, *, dry_run: bool = False) -> dict[str, Any]:
    report = await import_vehicles(settings, content, dry_run=dry_run)
    return {name: (r.created, r.updated, r.unchanged) for name, r in report.items()}


async def scalar(app: FastAPI, sql: str) -> Any:
    async with app.state.resources.engine.connect() as conn:
        return (await conn.execute(text(sql))).scalar_one()


async def execute(app: FastAPI, sql: str) -> None:
    async with app.state.resources.engine.begin() as conn:
        await conn.execute(text(sql))


async def test_import_links_vehicle_engine_and_parts(
    infra_settings: Settings, app: FastAPI
) -> None:
    report = await load(infra_settings, archive(tables()))
    assert set(report.values()) == {(1, 0, 0)}
    number = await scalar(
        app,
        "SELECT p.part_normalized FROM vehicle_models v"
        " JOIN vehicle_model_engines ve ON ve.vehicle_model_id = v.id"
        " JOIN engine_parts p ON p.engine_id = ve.engine_id WHERE v.key = 'bmw-3-e90'",
    )
    assert number == "0445110382"
    assert await scalar(app, "SELECT oe_normalized FROM part_cross_numbers") == "13537810702"


async def test_repeated_import_changes_nothing_and_correction_updates_row(
    infra_settings: Settings, app: FastAPI
) -> None:
    await load(infra_settings, archive(tables()))
    assert set((await load(infra_settings, archive(tables()))).values()) == {(0, 0, 1)}

    before = await scalar(app, "SELECT id FROM engines WHERE key = 'bmw-n47'")
    fixed = tables(
        engines=[engine(display_name="BMW N47 2.0d (Bosch)")],
        engine_parts=[part(confidence="low")],
    )
    report = await load(infra_settings, archive(fixed))
    assert report["Двигатели"] == (0, 1, 0)
    assert report["Детали"] == (0, 1, 0)
    # Та же запись, а не новая: ссылки автомобилей покупателей на двигатель не теряются.
    assert await scalar(app, "SELECT id FROM engines WHERE key = 'bmw-n47'") == before
    assert await scalar(app, "SELECT name FROM engines") == "BMW N47 2.0d (Bosch)"


async def test_rows_absent_from_new_file_are_kept_and_counted(
    infra_settings: Settings, app: FastAPI
) -> None:
    two = tables(engine_parts=[part(), part("0445110478")])
    await load(infra_settings, archive(two))
    report: dict[str, TableReport] = await import_vehicles(
        infra_settings, archive(tables()), dry_run=False
    )
    assert report["Детали"].missing_in_file == 1
    assert await scalar(app, "SELECT count(*) FROM engine_parts") == 2


async def test_dry_run_and_bad_file_write_nothing(infra_settings: Settings, app: FastAPI) -> None:
    report = await load(infra_settings, archive(tables()), dry_run=True)
    assert report["Двигатели"] == (1, 0, 0)  # отчёт такой же, как у настоящей загрузки
    with pytest.raises(ImportDataError):
        await load(infra_settings, archive(tables(vehicle_engines=[link(engine_key="nope")])))
    assert await scalar(app, "SELECT count(*) FROM engines") == 0
    assert await scalar(app, "SELECT count(*) FROM vehicle_models") == 0


async def test_existing_engine_with_same_name_is_adopted_with_its_links(
    infra_settings: Settings, app: FastAPI
) -> None:
    await execute(app, "INSERT INTO engines (id, name) VALUES (900, 'BMW bmw-n47 2.0d')")
    report = await load(infra_settings, archive(tables()))
    assert report["Двигатели"] == (0, 1, 0)
    assert await scalar(app, "SELECT key FROM engines WHERE id = 900") == "bmw-n47"


async def test_demo_reset_keeps_knowledge_base(infra_settings: Settings, app: FastAPI) -> None:
    demo_name = "BMW N47 2.0d"  # так же называется двигатель демо-каталога
    await load(infra_settings, archive(tables(engines=[engine(display_name=demo_name)])))
    async with app.state.resources.session_factory() as session:
        await seed_catalog(session, 40)  # не падает на одинаковом названии
        await reset_catalog(session)
        names = list((await session.execute(select(Engine.name))).scalars())
    assert names == [demo_name]
    assert await scalar(app, "SELECT count(*) FROM engine_parts") == 1
    assert await scalar(app, "SELECT count(*) FROM vehicle_model_engines") == 1
