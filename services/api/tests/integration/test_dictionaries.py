"""Справочники «Расширение»: производители, типы форсунок, приводы. Добавить, переименовать, удалить, порядок."""

from typing import Any

import httpx
import pytest

from app.modules.catalog.dictionaries import slugify
from tests.integration.test_catalog_admin import new_injector

ADMIN = "/admin/catalog"
DICTIONARIES = ["classes", "manufacturers", "types", "actuators"]
PUBLIC = {
    "classes": "/catalog/classes",
    "manufacturers": "/catalog/manufacturers",
    "types": "/catalog/types",
    "actuators": "/catalog/actuators",
}


async def items(
    client: httpx.AsyncClient, headers: dict[str, str], key: str
) -> list[dict[str, Any]]:
    # Класс 1 это «Форсунки»: типы, приводы и производители смотрим в его пределах.
    response = await client.get(f"{ADMIN}/{key}", params={"class_id": 1}, headers=headers)
    assert response.status_code == 200, response.text
    body: list[dict[str, Any]] = response.json()
    return body


async def add(
    client: httpx.AsyncClient, headers: dict[str, str], key: str, name: str
) -> httpx.Response:
    return await client.post(f"{ADMIN}/{key}", json={"name": name, "class_id": 1}, headers=headers)


# ------------------------------------------------------------------------------------ slug
@pytest.mark.parametrize(
    ("name", "slug"),
    [
        ("Common Rail", "common-rail"),
        ("Электромагнитная", "elektromagnitnaya"),
        ("  Пьезо  ", "pezo"),
        ("ТНВД Bosch №2", "tnvd-bosch-2"),
        ("!!!", "item"),
    ],
)
def test_slugify(name: str, slug: str) -> None:
    assert slugify(name) == slug


# ------------------------------------------------------------------------------------ CRUD
@pytest.mark.parametrize("key", DICTIONARIES)
async def test_admin_adds_renames_and_deletes_value(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int], key: str
) -> None:
    created = await add(client, admin_headers, key, "Новое значение")
    assert created.status_code == 201, created.text
    value = created.json()
    assert value["name"] == "Новое значение"
    assert value["slug"] == "novoe-znachenie"
    assert value["injectors_count"] == 0
    assert "Новое значение" in {i["name"] for i in await items(client, admin_headers, key)}
    assert "novoe-znachenie" in {i["slug"] for i in (await client.get(PUBLIC[key])).json()}

    renamed = await client.patch(
        f"{ADMIN}/{key}/{value['id']}", json={"name": "Переименованное"}, headers=admin_headers
    )
    assert renamed.status_code == 204
    after = {i["id"]: i for i in await items(client, admin_headers, key)}[value["id"]]
    assert after["name"] == "Переименованное"
    assert (
        after["slug"] == "novoe-znachenie"
    )  # slug стабилен: сохранённые адреса фильтров не ломаются

    deleted = await client.delete(f"{ADMIN}/{key}/{value['id']}", headers=admin_headers)
    assert deleted.status_code == 204
    assert value["id"] not in {i["id"] for i in await items(client, admin_headers, key)}


@pytest.mark.parametrize("key", DICTIONARIES)
async def test_duplicate_name_is_rejected_ignoring_case(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int], key: str
) -> None:
    first = (await items(client, admin_headers, key))[0]["name"]
    assert (await add(client, admin_headers, key, first.upper())).status_code == 409
    await add(client, admin_headers, key, "Другое")
    other = {i["name"]: i["id"] for i in await items(client, admin_headers, key)}["Другое"]
    renamed = await client.patch(
        f"{ADMIN}/{key}/{other}", json={"name": first}, headers=admin_headers
    )
    assert renamed.status_code == 409


async def test_slug_collision_gets_suffix(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    a = (await add(client, admin_headers, "types", "Тест 1")).json()
    b = (await add(client, admin_headers, "types", "Тест-1")).json()
    assert {a["slug"], b["slug"]} == {"test-1", "test-1-2"}


@pytest.mark.parametrize("key", DICTIONARIES)
async def test_name_validation_and_unknown_id(
    client: httpx.AsyncClient, admin_headers: dict[str, str], key: str
) -> None:
    assert (await add(client, admin_headers, key, "a")).status_code == 422
    assert (await add(client, admin_headers, key, "x" * 101)).status_code == 422
    missing = await client.patch(
        f"{ADMIN}/{key}/9999", json={"name": "Что-то"}, headers=admin_headers
    )
    assert missing.status_code == 404
    assert (await client.delete(f"{ADMIN}/{key}/9999", headers=admin_headers)).status_code == 404


# ------------------------------------------------------------------------------------ использование
async def test_value_in_use_cannot_be_deleted_and_shows_count(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    types = {t["slug"]: t for t in await items(client, admin_headers, "types")}
    assert types["common_rail"]["injectors_count"] > 0
    blocked = await client.delete(
        f"{ADMIN}/types/{types['common_rail']['id']}", headers=admin_headers
    )
    assert blocked.status_code == 409
    assert "используется" in blocked.json()["detail"]

    actuators = {a["slug"]: a for a in await items(client, admin_headers, "actuators")}
    assert actuators["piezo"]["injectors_count"] == 1
    piezo = await client.delete(
        f"{ADMIN}/actuators/{actuators['piezo']['id']}", headers=admin_headers
    )
    assert piezo.status_code == 409

    manufacturers = await items(client, admin_headers, "manufacturers")
    used = next(m for m in manufacturers if m["injectors_count"] > 0)
    deleted = await client.delete(f"{ADMIN}/manufacturers/{used['id']}", headers=admin_headers)
    assert deleted.status_code == 409


async def test_value_becomes_deletable_after_products_are_moved(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    actuators = {a["slug"]: a for a in await items(client, admin_headers, "actuators")}
    piezo, electro = actuators["piezo"]["id"], actuators["electromagnetic"]["id"]
    moved = await client.patch(
        f"{ADMIN}/injectors/{catalog['denso_new']}",
        json={"actuator_id": electro},
        headers=admin_headers,
    )
    assert moved.status_code == 200
    deleted = await client.delete(f"{ADMIN}/actuators/{piezo}", headers=admin_headers)
    assert deleted.status_code == 204


# ------------------------------------------------------------------------------------ порядок
async def test_move_changes_order_in_admin_and_public_lists(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    before = [t["slug"] for t in await items(client, admin_headers, "types")]
    assert before == ["common_rail", "pump_injector"]
    second = (await items(client, admin_headers, "types"))[1]["id"]
    up = await client.post(
        f"{ADMIN}/types/{second}/move", params={"direction": "up"}, headers=admin_headers
    )
    assert up.status_code == 204
    assert [t["slug"] for t in await items(client, admin_headers, "types")] == [
        "pump_injector",
        "common_rail",
    ]
    assert [t["slug"] for t in (await client.get("/catalog/types")).json()] == [
        "pump_injector",
        "common_rail",
    ]
    again = await client.post(  # на краю списка ничего не происходит
        f"{ADMIN}/types/{second}/move", params={"direction": "up"}, headers=admin_headers
    )
    assert again.status_code == 204


async def test_manufacturers_have_no_manual_order(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    first = (await items(client, admin_headers, "manufacturers"))[0]
    assert first["position"] is None
    response = await client.post(
        f"{ADMIN}/manufacturers/{first['id']}/move",
        params={"direction": "up"},
        headers=admin_headers,
    )
    assert response.status_code in (404, 405)  # маршрута перемещения у производителей нет


# ------------------------------------------------------------------------------------ новое значение работает везде
async def test_new_type_and_manufacturer_are_usable_in_catalog_and_filters(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    type_ = (await add(client, admin_headers, "types", "ТНВД рядный")).json()
    maker = (await add(client, admin_headers, "manufacturers", "Zexel")).json()
    created = await client.post(
        f"{ADMIN}/injectors",
        json=new_injector(
            maker["id"], type_id=type_["id"], oem_number="ZX-001", title="Zexel тест"
        ),
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    assert created.json()["type"]["slug"] == "tnvd-ryadnyy"
    assert created.json()["manufacturer"]["slug"] == "zexel"

    by_type = (await client.get("/catalog/injectors", params={"type": "tnvd-ryadnyy"})).json()
    by_maker = (await client.get("/catalog/injectors", params={"manufacturer": "zexel"})).json()
    assert [i["id"] for i in by_type["items"]] == [created.json()["id"]]
    assert [i["id"] for i in by_maker["items"]] == [created.json()["id"]]
    assert "zexel" in {m["slug"] for m in (await client.get("/catalog/manufacturers")).json()}


async def test_rename_is_visible_in_public_data_immediately(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    before = (await client.get(f"/catalog/injectors/{catalog['bosch_new']}")).json()  # прогрев кэша
    assert before["type"]["name"] == "Common Rail"
    await client.patch(f"{ADMIN}/types/1", json={"name": "Common Rail (CR)"}, headers=admin_headers)
    after = (await client.get(f"/catalog/injectors/{catalog['bosch_new']}")).json()
    assert after["type"]["name"] == "Common Rail (CR)"  # кэш каталога сброшен версией


async def test_unknown_type_or_actuator_in_product_is_404(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    mid = (await client.get("/catalog/manufacturers")).json()[0]["id"]
    bad_type = await client.post(
        f"{ADMIN}/injectors", json=new_injector(mid, type_id=999), headers=admin_headers
    )
    assert bad_type.status_code == 404
    patched = await client.patch(
        f"{ADMIN}/injectors/{catalog['bosch_new']}",
        json={"actuator_id": 999},
        headers=admin_headers,
    )
    assert patched.status_code == 404


# ------------------------------------------------------------------------------------ права
@pytest.mark.parametrize("key", DICTIONARIES)
async def test_dictionaries_require_admin(
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    master_headers: dict[str, str],
    key: str,
) -> None:
    for headers in (customer_headers, master_headers, {}):
        assert (await client.get(f"{ADMIN}/{key}", headers=headers)).status_code in (401, 403)
        assert (await add(client, headers, key, "Взлом")).status_code in (401, 403)
        assert (await client.delete(f"{ADMIN}/{key}/1", headers=headers)).status_code in (
            401,
            403,
        )
