"""Админка базы знаний: подтверждение спорных строк, просмотр двигателей, машины, которых не хватает."""

from typing import Any

import httpx
from fastapi import FastAPI

from app.cli import import_vehicles
from app.core.config import Settings
from tests.integration.test_vehicles import add_car, get, set_article
from tests.vehicle_data import archive, engine, link, part, tables

ADMIN = "/admin/vehicles"

DATA = archive(
    tables(
        engines=[engine(), engine("bmw-n57", aliases="N57D30")],
        vehicle_engines=[
            link(),
            link(engine_key="bmw-n57", trade_name="330d", confidence="low"),
        ],
        engine_parts=[part(), part("0445110999", confidence="low", note="источники спорят")],
    )
)


async def review(
    client: httpx.AsyncClient, headers: dict[str, str], what: str, row_id: int, value: str | None
) -> None:
    response = await client.put(
        f"{ADMIN}/{what}/{row_id}/review", json={"review": value}, headers=headers
    )
    assert response.status_code == 204, response.text


async def test_confirmed_part_becomes_visible_and_survives_reimport(
    infra_settings: Settings,
    app: FastAPI,
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    customer_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    await import_vehicles(infra_settings, DATA, dry_run=False)
    await set_article(app, catalog["bosch_new"], "0445110999")
    car = await add_car(client, customer_headers)
    params = {"engine_id": car["engine"]["id"]}

    async def numbers() -> list[str]:
        body = await get(client, f"/garage/{car['id']}/parts", customer_headers)
        return [p["part_number"] for p in body["parts"]]

    async def fitting() -> int:
        return len((await client.get("/catalog/injectors", params=params)).json()["items"])

    [disputed] = (await get(client, f"{ADMIN}/disputed", admin_headers))["parts"]
    assert disputed["part_number"] == "0445110999"
    assert disputed["note"] == "источники спорят"
    assert await numbers() == ["0 445 110 382"]
    assert await fitting() == 0  # ответ попал в кэш каталога

    await review(client, admin_headers, "parts", disputed["id"], "confirmed")
    assert await numbers() == ["0 445 110 382", "0445110999"]
    assert await fitting() == 1  # кэш сброшен

    await import_vehicles(infra_settings, DATA, dry_run=False)
    assert "0445110999" in await numbers()  # решение администратора загрузка не отменяет

    await review(client, admin_headers, "parts", disputed["id"], None)
    assert await numbers() == ["0 445 110 382"]


async def test_wrong_part_and_link_can_be_hidden(
    infra_settings: Settings,
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    customer_headers: dict[str, str],
) -> None:
    await import_vehicles(infra_settings, DATA, dry_run=False)
    [row] = await get(client, f"{ADMIN}/engines?q=N47", admin_headers)
    assert (row["parts_count"], row["models_count"]) == (2, 1)
    detail = await get(client, f"{ADMIN}/engines/{row['id']}", admin_headers)
    assert detail["links"][0]["vehicle"] == "BMW 3 Series E90"
    good = next(p for p in detail["parts"] if p["confidence"] == "medium")

    car = await add_car(client, customer_headers)
    await review(client, admin_headers, "parts", good["id"], "hidden")
    body = await get(client, f"/garage/{car['id']}/parts", customer_headers)
    assert body["parts"] == []

    await review(client, admin_headers, "links", detail["links"][0]["id"], "hidden")
    url = f"/vehicles/models/{car['vehicle_model_id']}/engines"
    assert await get(client, url, customer_headers) == []
    # Решённые строки остаются в списке: решение можно отменить.
    after = await get(client, f"{ADMIN}/disputed", admin_headers)
    assert good["id"] in [p["id"] for p in after["parts"]]
    assert after["parts"][0]["review"] is None  # ждущие решения первыми


async def test_confirmed_link_offers_engine_and_search_uses_aliases(
    infra_settings: Settings,
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    customer_headers: dict[str, str],
) -> None:
    await import_vehicles(infra_settings, DATA, dry_run=False)
    [found] = await get(client, f"{ADMIN}/engines?q=n57d30", admin_headers)
    [low] = (await get(client, f"{ADMIN}/disputed", admin_headers))["links"]
    assert low["engine_id"] == found["id"]
    await review(client, admin_headers, "links", low["id"], "confirmed")
    [model] = await get(client, "/vehicles/models?make=BMW", customer_headers)
    engines = await get(client, f"/vehicles/models/{model['id']}/engines", customer_headers)
    assert len(engines) == 2


async def test_missing_vehicles_are_counted_without_owners(
    infra_settings: Settings,
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    customer_headers: dict[str, str],
) -> None:
    await import_vehicles(infra_settings, DATA, dry_run=False)
    await add_car(client, customer_headers)  # из базы: в список не попадает
    cars: list[dict[str, Any]] = [
        {"make": "BMW", "model": "X5", "engine_text": "M57"},
        {"make": "bmw", "model": "x5", "engine_text": "m57"},
        {"make": "ЗИЛ", "model": "130"},
    ]
    for car in cars:
        response = await client.post("/garage", json=car, headers=customer_headers)
        assert response.status_code == 201
    missing = await get(client, f"{ADMIN}/missing", admin_headers)
    assert [m["count"] for m in missing] == [2, 1]
    assert missing[1] == {"make": "ЗИЛ", "model": "130", "engine": None, "count": 1}


async def test_knowledge_admin_is_closed_for_others(
    client: httpx.AsyncClient, customer_headers: dict[str, str], admin_headers: dict[str, str]
) -> None:
    calls = [
        ("GET", f"{ADMIN}/disputed"),
        ("GET", f"{ADMIN}/engines"),
        ("GET", f"{ADMIN}/engines/1"),
        ("GET", f"{ADMIN}/missing"),
        ("PUT", f"{ADMIN}/parts/1/review"),
        ("PUT", f"{ADMIN}/links/1/review"),
    ]
    for method, url in calls:
        body = {"review": "hidden"} if method == "PUT" else None
        assert (await client.request(method, url, json=body)).status_code == 401, url
        denied = await client.request(method, url, json=body, headers=customer_headers)
        assert denied.status_code == 403, url
    unknown = await client.put(
        f"{ADMIN}/parts/99999/review", json={"review": "hidden"}, headers=admin_headers
    )
    assert unknown.status_code == 404
    wrong = await client.put(
        f"{ADMIN}/parts/1/review", json={"review": "maybe"}, headers=admin_headers
    )
    assert wrong.status_code == 422
