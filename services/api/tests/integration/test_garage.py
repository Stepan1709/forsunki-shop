"""«Мои автомобили»: автомобили пользователя, двигатель из справочника или текстом, подбор товаров по двигателю."""

import asyncio
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.integration.conftest import create_user

GARAGE = "/garage"


async def add(client: httpx.AsyncClient, headers: dict[str, str], **body: Any) -> httpx.Response:
    payload = {"make": "Mercedes-Benz", "model": "C220", **body}
    return await client.post(GARAGE, json=payload, headers=headers)


async def om651_id(client: httpx.AsyncClient) -> int:
    found = (await client.get("/catalog/engines", params={"q": "OM651"})).json()
    return int(found[0]["id"])


# ------------------------------------------------------------------------------------ автомобили
async def test_add_vehicle_without_engine_and_list_it(
    client: httpx.AsyncClient, customer_headers: dict[str, str]
) -> None:
    created = await add(client, customer_headers)
    assert created.status_code == 201, created.text
    body = created.json()
    assert (body["make"], body["model"]) == ("Mercedes-Benz", "C220")
    assert body["engine"] is None
    assert body["engine_text"] is None

    listed = (await client.get(GARAGE, headers=customer_headers)).json()
    assert [v["id"] for v in listed] == [body["id"]]


async def test_engine_from_directory_is_stored_with_name(
    client: httpx.AsyncClient, customer_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    engine_id = await om651_id(client)
    created = (await add(client, customer_headers, engine_id=engine_id)).json()
    assert created["engine"] == {"id": engine_id, "name": "Mercedes-Benz OM651 2.1 CDI"}
    assert created["engine_text"] is None


async def test_engine_outside_directory_is_kept_as_text(
    client: httpx.AsyncClient, customer_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    created = (await add(client, customer_headers, engine_text="  Редкий мотор 1.0  ")).json()
    assert created["engine"] is None
    assert created["engine_text"] == "Редкий мотор 1.0"  # пробелы по краям убраны


async def test_engine_id_wins_over_text(
    client: httpx.AsyncClient, customer_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    engine_id = await om651_id(client)
    created = (
        await add(client, customer_headers, engine_id=engine_id, engine_text="что-то ещё")
    ).json()
    assert created["engine"]["id"] == engine_id
    assert created["engine_text"] is None  # текстовой копии нет: одновременно задан один вариант


async def test_blank_engine_text_means_no_engine(
    client: httpx.AsyncClient, customer_headers: dict[str, str]
) -> None:
    created = (await add(client, customer_headers, engine_text="   ")).json()
    assert created["engine_text"] is None


async def test_unknown_engine_id_is_404(
    client: httpx.AsyncClient, customer_headers: dict[str, str]
) -> None:
    assert (await add(client, customer_headers, engine_id=99999)).status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"make": "a"},
        {"make": "   "},
        {"model": ""},
        {"model": "   "},
        {"make": "x" * 61},
        {"engine_text": "y" * 101},
    ],
)
async def test_validation(
    client: httpx.AsyncClient, customer_headers: dict[str, str], body: dict[str, Any]
) -> None:
    assert (await add(client, customer_headers, **body)).status_code == 422


async def test_year_and_vin_are_not_stored(
    client: httpx.AsyncClient, customer_headers: dict[str, str]
) -> None:
    body = (await add(client, customer_headers, year=2015, vin="WDD1234567890")).json()
    assert "year" not in body
    assert "vin" not in body


async def test_vehicle_limit(client: httpx.AsyncClient, customer_headers: dict[str, str]) -> None:
    for n in range(5):
        assert (await add(client, customer_headers, model=f"M{n}")).status_code == 201
    over = await add(client, customer_headers, model="лишний")
    assert over.status_code == 409
    assert "не больше 5" in over.json()["detail"]


async def test_update_replaces_fields_and_can_clear_engine(
    client: httpx.AsyncClient, customer_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    engine_id = await om651_id(client)
    created = (await add(client, customer_headers, engine_id=engine_id)).json()
    url = f"{GARAGE}/{created['id']}"
    changed = await client.put(
        url, json={"make": "BMW", "model": "320d", "engine_text": "N47"}, headers=customer_headers
    )
    assert changed.status_code == 200, changed.text
    assert (changed.json()["make"], changed.json()["engine"], changed.json()["engine_text"]) == (
        "BMW",
        None,
        "N47",
    )
    cleared = await client.put(url, json={"make": "BMW", "model": "320d"}, headers=customer_headers)
    assert cleared.json()["engine_text"] is None  # без двигателя вообще


async def test_delete_vehicle(client: httpx.AsyncClient, customer_headers: dict[str, str]) -> None:
    created = (await add(client, customer_headers)).json()
    url = f"{GARAGE}/{created['id']}"
    assert (await client.delete(url, headers=customer_headers)).status_code == 204
    assert (await client.get(GARAGE, headers=customer_headers)).json() == []
    assert (await client.delete(url, headers=customer_headers)).status_code == 404


# ------------------------------------------------------------------------------------ чужие данные и права
async def test_user_cannot_see_change_or_delete_other_users_vehicle(
    app: FastAPI, client: httpx.AsyncClient, customer_headers: dict[str, str]
) -> None:
    _, other = await create_user(app, "other@example.com")
    mine = (await add(client, customer_headers)).json()
    url = f"{GARAGE}/{mine['id']}"

    assert (await client.get(GARAGE, headers=other)).json() == []  # чужой список пуст
    put = await client.put(url, json={"make": "Чужая", "model": "X"}, headers=other)
    assert put.status_code == 404  # как несуществующий: id не перебрать
    assert (await client.delete(url, headers=other)).status_code == 404
    assert (await client.get(GARAGE, headers=customer_headers)).json()[0]["make"] == "Mercedes-Benz"


async def test_garage_requires_login(client: httpx.AsyncClient) -> None:
    assert (await client.get(GARAGE)).status_code == 401
    assert (await client.post(GARAGE, json={"make": "BMW", "model": "X"})).status_code == 401
    assert (await client.delete(f"{GARAGE}/1")).status_code == 401


async def test_limit_is_per_user(
    app: FastAPI, client: httpx.AsyncClient, customer_headers: dict[str, str]
) -> None:
    _, other = await create_user(app, "other2@example.com")
    for n in range(5):
        await add(client, customer_headers, model=f"M{n}")
    assert (await add(client, other)).status_code == 201  # у другого пользователя свой счёт


# ------------------------------------------------------------------------------------ база
async def test_database_rejects_engine_id_with_text(
    app: FastAPI,
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    created = (await add(client, customer_headers)).json()
    async with app.state.resources.engine.begin() as conn:
        with pytest.raises(IntegrityError):
            await conn.execute(
                text("UPDATE user_vehicles SET engine_id = 1, engine_text = 'x' WHERE id = :id"),
                {"id": created["id"]},
            )


async def test_deleting_engine_keeps_vehicle_without_engine(
    app: FastAPI,
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    engine_id = await om651_id(client)
    await add(client, customer_headers, engine_id=engine_id)
    async with app.state.resources.engine.begin() as conn:
        await conn.execute(
            text("DELETE FROM injector_engines WHERE engine_id = :e"), {"e": engine_id}
        )
        await conn.execute(text("DELETE FROM engines WHERE id = :e"), {"e": engine_id})
    vehicle = (await client.get(GARAGE, headers=customer_headers)).json()[0]
    assert vehicle["engine"] is None  # автомобиль остался, подбор для него недоступен


# ------------------------------------------------------------------------------------ каталог: двигатели и подбор
async def test_engine_search_for_autocomplete(
    client: httpx.AsyncClient, catalog: dict[str, int]
) -> None:
    found = (
        await client.get("/catalog/engines", params={"q": "om65"})
    ).json()  # без учёта регистра
    assert [e["name"] for e in found] == ["Mercedes-Benz OM651 2.1 CDI"]
    assert (await client.get("/catalog/engines", params={"q": "нет такого"})).json() == []
    assert (await client.get("/catalog/engines", params={"q": "a"})).status_code == 422
    assert (await client.get("/catalog/engines")).status_code == 422


async def test_engine_search_escapes_wildcards(
    client: httpx.AsyncClient, catalog: dict[str, int]
) -> None:
    assert (await client.get("/catalog/engines", params={"q": "%%"})).json() == []
    assert (await client.get("/catalog/engines", params={"q": "__"})).json() == []


async def test_catalog_filters_products_by_engine(
    client: httpx.AsyncClient, catalog: dict[str, int]
) -> None:
    om651 = await om651_id(client)
    cbab = int((await client.get("/catalog/engines", params={"q": "CBAB"})).json()[0]["id"])
    on_om651 = (await client.get("/catalog/injectors", params={"engine_id": om651})).json()["items"]
    assert {i["id"] for i in on_om651} == {catalog["bosch_new"], catalog["bosch_reman"]}
    on_cbab = (await client.get("/catalog/injectors", params={"engine_id": cbab})).json()["items"]
    assert {i["id"] for i in on_cbab} == {catalog["denso_new"], catalog["bosch_pd"]}
    assert (await client.get("/catalog/injectors", params={"engine_id": 99999})).json()[
        "items"
    ] == []
    everything = (await client.get("/catalog/injectors")).json()["items"]
    assert len(everything) > len(on_om651)  # без фильтра видны все (кэш не путает ключи)


async def test_parallel_adding_does_not_exceed_the_limit(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    _, headers = await create_user(app, "racer@example.com")
    body = {"make": "BMW", "model": "X5"}
    answers = await asyncio.gather(
        *(client.post("/garage", json=body, headers=headers) for _ in range(9))
    )
    limit = app.state.settings.user_vehicles_max
    assert sorted(a.status_code for a in answers) == [201] * limit + [409] * (9 - limit)
