"""Выбор автомобиля по базе знаний, детали для него и поиск по номерам автопроизводителей."""

from typing import Any

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import text

from app.cli import import_vehicles
from app.core.config import Settings
from tests.vehicle_data import archive, cross, engine, link, part, tables, vehicle


@pytest_asyncio.fixture
async def knowledge(infra_settings: Settings, app: FastAPI) -> None:
    data = tables(
        engines=[engine(), engine("bmw-n57")],
        vehicles=[vehicle(), vehicle("bmw-3-f30", generation="F30", year_from="2011", year_to="")],
        vehicle_engines=[
            link(),
            link(trade_name="318d", power_hp="143"),
            link(engine_key="bmw-n57", trade_name="330d", confidence="low"),
        ],
        engine_parts=[
            part(),
            part("0445110478", parent_part_number="0445110382"),
            part("0445110999", confidence="low"),
            part("DLLA 1234", part_kind="nozzle", parent_part_number="0445110382"),
        ],
        part_numbers=[cross()],
    )
    await import_vehicles(infra_settings, archive(data), dry_run=False)


async def get(client: httpx.AsyncClient, url: str, headers: dict[str, str]) -> Any:
    response = await client.get(url, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


async def add_car(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, Any]:
    models = await get(client, "/vehicles/models?make=BMW", headers)
    engines = await get(client, f"/vehicles/models/{models[0]['id']}/engines", headers)
    response = await client.post(
        "/garage",
        json={"vehicle_model_id": models[0]["id"], "engine_id": engines[0]["id"]},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def set_article(app: FastAPI, injector_id: int, number: str) -> None:
    async with app.state.resources.engine.begin() as conn:
        await conn.execute(
            text("UPDATE injectors SET oem_number = :n, oem_normalized = :n WHERE id = :i"),
            {"n": number, "i": injector_id},
        )


async def test_choice_goes_from_make_to_model_to_its_engines(
    client: httpx.AsyncClient, customer_headers: dict[str, str], knowledge: None
) -> None:
    [make] = await get(client, "/vehicles/makes", customer_headers)
    assert make["name"] == "BMW"
    assert "бмв" in make["search"]
    models = await get(client, "/vehicles/models?make=BMW", customer_headers)
    assert [(m["title"], m["year_from"], m["year_to"]) for m in models] == [
        ("3 Series E90", 2005, 2012),
        ("3 Series F30", 2011, None),
    ]
    engines = await get(client, f"/vehicles/models/{models[0]['id']}/engines", customer_headers)
    # Две модификации одного двигателя это одна строка; связь с низкой уверенностью не показывается.
    assert [(e["name"], e["trade_names"]) for e in engines] == [
        ("BMW bmw-n47 2.0d", ["320d", "318d"])
    ]
    assert await get(client, "/vehicles/models?make=Nope", customer_headers) == []
    missing = await client.get("/vehicles/models/99999/engines", headers=customer_headers)
    assert missing.status_code == 404


async def test_lists_require_login(client: httpx.AsyncClient, knowledge: None) -> None:
    for url in ("/vehicles/makes", "/vehicles/models?make=BMW", "/vehicles/models/1/engines"):
        assert (await client.get(url)).status_code == 401, url
    assert (await client.get("/garage/1/parts")).status_code == 401


async def test_car_from_directory_takes_names_from_it(
    client: httpx.AsyncClient, customer_headers: dict[str, str], knowledge: None
) -> None:
    car = await add_car(client, customer_headers)
    assert (car["make"], car["model"]) == ("BMW", "3 Series E90")
    assert car["vehicle_model_id"]
    unknown = await client.post(
        "/garage", json={"vehicle_model_id": 99999}, headers=customer_headers
    )
    assert unknown.status_code == 404
    empty = await client.post("/garage", json={"make": "BMW"}, headers=customer_headers)
    assert empty.status_code == 422


async def test_parts_for_own_car_with_shop_products(
    app: FastAPI,
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    admin_headers: dict[str, str],
    catalog: dict[str, int],
    knowledge: None,
) -> None:
    car = await add_car(client, customer_headers)
    await set_article(app, catalog["bosch_new"], "0445110382")
    body = await get(client, f"/garage/{car['id']}/parts", customer_headers)

    assert [p["kind"] for p in body["parts"]] == ["injector", "nozzle"]
    injector, nozzle = body["parts"]
    assert injector["other_numbers"] == ["0445110478"]  # второй номер той же форсунки, а не деталь
    assert injector["oe_numbers"] == [{"brand": "BMW", "number": "13 53 7 810 702"}]
    assert [p["id"] for p in injector["products"]] == [catalog["bosch_new"]]
    assert nozzle["for_part"] == "0445110382"
    assert nozzle["products"] == []
    assert body["several_injectors"] is False
    assert "0445110999" not in str(body)  # низкая уверенность

    # Чужой автомобиль неотличим от несуществующего.
    foreign = await client.get(f"/garage/{car['id']}/parts", headers=admin_headers)
    assert foreign.status_code == 404


@pytest.mark.parametrize(
    ("first_note", "second_note", "expected", "several"),
    [
        # Модель покупателя (E90) названа только у одной: она первая, выбор однозначен.
        ("F10, F11", "E90 320d; OE 13537810702", [False, True], False),
        # Названа у обеих или ни у одной: надо сверить номер на своей форсунке.
        ("E90 до 2010", "E90 с 2010", [True, True], True),
        ("F10", "F20", [False, False], True),
        ("E9", "E901", [False, False], True),  # совпадение только целым словом
    ],
)
async def test_parts_named_for_the_car_come_first(
    infra_settings: Settings,
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    app: FastAPI,
    first_note: str,
    second_note: str,
    expected: list[bool],
    several: bool,
) -> None:
    parts = [part("0445110001", fits_note=first_note), part(fits_note=second_note)]
    await import_vehicles(infra_settings, archive(tables(engine_parts=parts)), dry_run=False)
    car = await add_car(client, customer_headers)
    body = await get(client, f"/garage/{car['id']}/parts", customer_headers)
    assert sorted(p["for_model"] for p in body["parts"]) == expected
    assert body["parts"][0]["for_model"] is any(expected)
    assert body["several_injectors"] is several
    # Номер BMW показан отдельной строкой, в примечании его повторять незачем.
    assert "OE" not in "".join(p["fits_note"] for p in body["parts"])


async def test_car_without_directory_engine_has_no_parts(
    client: httpx.AsyncClient, customer_headers: dict[str, str]
) -> None:
    created = await client.post(
        "/garage", json={"make": "ЗИЛ", "model": "130"}, headers=customer_headers
    )
    car_id = created.json()["id"]
    response = await client.get(f"/garage/{car_id}/parts", headers=customer_headers)
    assert response.status_code == 404


async def test_catalog_uses_knowledge_for_fit_card_and_oe_search(
    app: FastAPI,
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    catalog: dict[str, int],
    knowledge: None,
) -> None:
    await set_article(app, catalog["bosch_new"], "0445110382")
    car = await add_car(client, customer_headers)
    engine_id = car["engine"]["id"]

    async def ids(**params: Any) -> list[int]:
        page = (await client.get("/catalog/injectors", params=params)).json()
        return [i["id"] for i in page["items"]]

    assert await ids(engine_id=engine_id) == [catalog["bosch_new"]]
    assert await ids(q="13537810702") == [catalog["bosch_new"]]  # номер BMW находит деталь Bosch
    card = (await client.get(f"/catalog/injectors/{catalog['bosch_new']}")).json()
    assert engine_id in [e["id"] for e in card["engines"]]


@pytest.mark.parametrize("number", ["0 445 110 382", "13-53-7-810-702"])
async def test_known_number_is_found_without_login(
    client: httpx.AsyncClient, knowledge: None, number: str
) -> None:
    [known] = (await client.get("/vehicles/numbers", params={"q": number})).json()
    assert known["part_numbers"] == ["0 445 110 382"]
    assert known["engines"] == ["BMW bmw-n47 2.0d"]
    for unknown in ("0445110999", "1353", "zzzzzz"):  # низкая уверенность, коротко, нет в базе
        assert (await client.get("/vehicles/numbers", params={"q": unknown})).json() == []
