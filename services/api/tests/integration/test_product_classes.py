"""Классы товаров: у каждого класса свои типы и приводы, производители привязаны к классам связью."""

from typing import Any

import httpx

from tests.integration.test_catalog_admin import new_injector

ADMIN = "/admin/catalog"


async def make_class(
    client: httpx.AsyncClient, headers: dict[str, str], name: str = "ТНВД"
) -> dict[str, Any]:
    response = await client.post(f"{ADMIN}/classes", json={"name": name}, headers=headers)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def make_item(
    client: httpx.AsyncClient, headers: dict[str, str], key: str, name: str, class_id: int
) -> dict[str, Any]:
    response = await client.post(
        f"{ADMIN}/{key}", json={"name": name, "class_id": class_id}, headers=headers
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def listing(
    client: httpx.AsyncClient, headers: dict[str, str], key: str, class_id: int
) -> list[dict[str, Any]]:
    response = await client.get(f"{ADMIN}/{key}", params={"class_id": class_id}, headers=headers)
    assert response.status_code == 200, response.text
    body: list[dict[str, Any]] = response.json()
    return body


# ------------------------------------------------------------------------------------ классы
async def test_classes_are_managed_by_admin_and_listed_publicly(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    tnvd = await make_class(client, admin_headers)
    assert tnvd["slug"] == "tnvd"
    public = (await client.get("/catalog/classes")).json()
    assert [c["slug"] for c in public] == ["injectors", "tnvd"]

    renamed = await client.patch(
        f"{ADMIN}/classes/{tnvd['id']}", json={"name": "Насосы ТНВД"}, headers=admin_headers
    )
    assert renamed.status_code == 204
    after = {c["slug"]: c for c in (await client.get("/catalog/classes")).json()}
    assert after["tnvd"]["name"] == "Насосы ТНВД"  # slug остался прежним

    up = await client.post(
        f"{ADMIN}/classes/{tnvd['id']}/move", params={"direction": "up"}, headers=admin_headers
    )
    assert up.status_code == 204
    assert [c["slug"] for c in (await client.get("/catalog/classes")).json()] == [
        "tnvd",
        "injectors",
    ]


async def test_class_with_products_or_dictionaries_cannot_be_deleted(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    blocked = await client.delete(f"{ADMIN}/classes/1", headers=admin_headers)
    assert blocked.status_code == 409  # в классе «Форсунки» есть товары

    tnvd = await make_class(client, admin_headers)
    await make_item(client, admin_headers, "types", "Рядный", tnvd["id"])
    with_types = await client.delete(f"{ADMIN}/classes/{tnvd['id']}", headers=admin_headers)
    assert with_types.status_code == 409  # сначала удаляют типы и приводы класса

    empty = await make_class(client, admin_headers, "Пустой")
    assert (
        await client.delete(f"{ADMIN}/classes/{empty['id']}", headers=admin_headers)
    ).status_code == 204


# ------------------------------------------------------------------------------------ типы и приводы по классам
async def test_types_and_actuators_are_separate_per_class(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    tnvd = await make_class(client, admin_headers)
    await make_item(client, admin_headers, "types", "Рядный", tnvd["id"])
    # Такое же название допустимо в другом классе: уникальность в пределах класса.
    same = await make_item(client, admin_headers, "types", "Common Rail", tnvd["id"])
    assert same["slug"] == "common-rail"

    assert [t["name"] for t in await listing(client, admin_headers, "types", tnvd["id"])] == [
        "Рядный",
        "Common Rail",
    ]
    assert [t["slug"] for t in await listing(client, admin_headers, "types", 1)] == [
        "common_rail",
        "pump_injector",
    ]
    public = (await client.get("/catalog/types", params={"class": "tnvd"})).json()
    assert [t["name"] for t in public] == ["Рядный", "Common Rail"]  # типы форсунок в ТНВД не видны
    assert [
        a["slug"] for a in (await client.get("/catalog/actuators", params={"class": "tnvd"})).json()
    ] == []
    assert len((await client.get("/catalog/types")).json()) == 4  # без class видны все


async def test_duplicate_name_is_checked_within_class_only(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    tnvd = await make_class(client, admin_headers)
    await make_item(client, admin_headers, "types", "Рядный", tnvd["id"])
    again = await client.post(
        f"{ADMIN}/types", json={"name": "РЯДНЫЙ", "class_id": tnvd["id"]}, headers=admin_headers
    )
    assert again.status_code == 409
    other_class = await client.post(
        f"{ADMIN}/types", json={"name": "Рядный", "class_id": 1}, headers=admin_headers
    )
    assert other_class.status_code == 201


async def test_scoped_dictionaries_require_a_known_class(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    for key in ("types", "actuators"):
        assert (await client.get(f"{ADMIN}/{key}", headers=admin_headers)).status_code == 422
        unknown = await client.get(
            f"{ADMIN}/{key}", params={"class_id": 999}, headers=admin_headers
        )
        assert unknown.status_code == 404
        no_class = await client.post(
            f"{ADMIN}/{key}", json={"name": "Что-то"}, headers=admin_headers
        )
        assert no_class.status_code == 422


async def test_order_is_kept_within_the_class(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    tnvd = await make_class(client, admin_headers)
    first = await make_item(client, admin_headers, "types", "Первый", tnvd["id"])
    second = await make_item(client, admin_headers, "types", "Второй", tnvd["id"])
    await client.post(
        f"{ADMIN}/types/{second['id']}/move", params={"direction": "up"}, headers=admin_headers
    )
    assert [t["name"] for t in await listing(client, admin_headers, "types", tnvd["id"])] == [
        "Второй",
        "Первый",
    ]
    assert first["id"] != second["id"]
    # порядок типов форсунок не затронут
    assert [t["slug"] for t in await listing(client, admin_headers, "types", 1)] == [
        "common_rail",
        "pump_injector",
    ]


# ------------------------------------------------------------------------------------ производители
async def test_manufacturer_is_linked_to_other_class_without_duplicate(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    tnvd = await make_class(client, admin_headers)
    before = (await client.get("/catalog/manufacturers")).json()
    bosch = next(m for m in before if m["slug"] == "bosch")

    # Имя уже есть: Bosch привязывается к классу ТНВД, а не создаётся второй.
    linked = await make_item(client, admin_headers, "manufacturers", "bosch", tnvd["id"])
    assert linked["id"] == bosch["id"]
    assert len((await client.get("/catalog/manufacturers")).json()) == len(before)

    in_tnvd = (await client.get("/catalog/manufacturers", params={"class": "tnvd"})).json()
    assert [m["slug"] for m in in_tnvd] == ["bosch"]
    in_injectors = (
        await client.get("/catalog/manufacturers", params={"class": "injectors"})
    ).json()
    assert {m["slug"] for m in in_injectors} == {"bosch", "denso"}

    # Повторная привязка того же производителя к тому же классу: понятная ошибка.
    again = await client.post(
        f"{ADMIN}/manufacturers",
        json={"name": "Bosch", "class_id": tnvd["id"]},
        headers=admin_headers,
    )
    assert again.status_code == 409


async def test_new_manufacturer_is_created_and_linked_to_chosen_class(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    tnvd = await make_class(client, admin_headers)
    zexel = await make_item(client, admin_headers, "manufacturers", "Zexel", tnvd["id"])
    assert [
        m["slug"]
        for m in (await client.get("/catalog/manufacturers", params={"class": "tnvd"})).json()
    ] == ["zexel"]
    assert "zexel" not in {  # в классе «Форсунки» его нет
        m["slug"]
        for m in (await client.get("/catalog/manufacturers", params={"class": "injectors"})).json()
    }
    counts = await listing(client, admin_headers, "manufacturers", tnvd["id"])
    assert counts == [
        {
            "id": zexel["id"],
            "name": "Zexel",
            "slug": "zexel",
            "position": None,
            "injectors_count": 0,
        }
    ]


async def test_link_and_unlink_existing_manufacturer(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    tnvd = await make_class(client, admin_headers)
    denso = next(
        m for m in (await client.get("/catalog/manufacturers")).json() if m["slug"] == "denso"
    )
    url = f"{ADMIN}/classes/{tnvd['id']}/manufacturers/{denso['id']}"
    assert (await client.post(url, headers=admin_headers)).status_code == 204
    assert (await client.post(url, headers=admin_headers)).status_code == 204  # повтор безопасен
    assert [
        m["slug"]
        for m in (await client.get("/catalog/manufacturers", params={"class": "tnvd"})).json()
    ] == ["denso"]
    assert (await client.delete(url, headers=admin_headers)).status_code == 204
    assert (await client.get("/catalog/manufacturers", params={"class": "tnvd"})).json() == []
    missing = await client.post(
        f"{ADMIN}/classes/{tnvd['id']}/manufacturers/9999", headers=admin_headers
    )
    assert missing.status_code == 404


async def test_manufacturer_with_products_cannot_be_unlinked_from_class(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    bosch = next(
        m for m in (await client.get("/catalog/manufacturers")).json() if m["slug"] == "bosch"
    )
    blocked = await client.delete(
        f"{ADMIN}/classes/1/manufacturers/{bosch['id']}", headers=admin_headers
    )
    assert blocked.status_code == 409
    assert "товары этого класса" in blocked.json()["detail"]


# ------------------------------------------------------------------------------------ товары
async def test_product_must_use_values_of_its_own_class(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    tnvd = await make_class(client, admin_headers)
    type_ = await make_item(client, admin_headers, "types", "Рядный", tnvd["id"])
    actuator = await make_item(client, admin_headers, "actuators", "Механический", tnvd["id"])
    zexel = await make_item(client, admin_headers, "manufacturers", "Zexel", tnvd["id"])
    body = new_injector(zexel["id"], class_id=tnvd["id"], type_id=type_["id"], oem_number="TN-1")

    wrong_type = await client.post(
        f"{ADMIN}/injectors", json={**body, "type_id": 1}, headers=admin_headers
    )
    assert wrong_type.status_code == 422
    wrong_actuator = await client.post(
        f"{ADMIN}/injectors", json={**body, "actuator_id": 1}, headers=admin_headers
    )
    assert wrong_actuator.status_code == 422
    not_linked = await client.post(
        f"{ADMIN}/injectors",
        json={
            **body,
            "manufacturer_id": (await client.get("/catalog/manufacturers")).json()[0]["id"],
        },
        headers=admin_headers,
    )
    assert not_linked.status_code == 422  # Bosch не привязан к классу ТНВД
    unknown_class = await client.post(
        f"{ADMIN}/injectors", json={**body, "class_id": 999}, headers=admin_headers
    )
    assert unknown_class.status_code == 404

    created = await client.post(
        f"{ADMIN}/injectors", json={**body, "actuator_id": actuator["id"]}, headers=admin_headers
    )
    assert created.status_code == 201, created.text
    assert created.json()["product_class"]["slug"] == "tnvd"
    assert created.json()["type"]["name"] == "Рядный"


async def test_update_validates_against_the_class_and_class_is_immutable(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    tnvd = await make_class(client, admin_headers)
    foreign = await make_item(client, admin_headers, "types", "Рядный", tnvd["id"])
    url = f"{ADMIN}/injectors/{catalog['bosch_new']}"
    wrong = await client.patch(url, json={"type_id": foreign["id"]}, headers=admin_headers)
    assert wrong.status_code == 422  # тип другого класса

    moved = await client.patch(url, json={"class_id": tnvd["id"]}, headers=admin_headers)
    assert moved.status_code == 200
    assert moved.json()["product_class"]["slug"] == "injectors"  # класс после создания не меняется


async def test_catalog_filters_by_class_including_new_block(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    tnvd = await make_class(client, admin_headers)
    type_ = await make_item(client, admin_headers, "types", "Рядный", tnvd["id"])
    zexel = await make_item(client, admin_headers, "manufacturers", "Zexel", tnvd["id"])
    created = await client.post(
        f"{ADMIN}/injectors",
        json=new_injector(
            zexel["id"], class_id=tnvd["id"], type_id=type_["id"], oem_number="TN-2", is_new=True
        ),
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    pump_id = created.json()["id"]

    in_tnvd = (await client.get("/catalog/injectors", params={"class": "tnvd"})).json()["items"]
    assert [i["id"] for i in in_tnvd] == [pump_id]
    in_injectors = (await client.get("/catalog/injectors", params={"class": "injectors"})).json()[
        "items"
    ]
    assert pump_id not in {i["id"] for i in in_injectors}
    assert len((await client.get("/catalog/injectors")).json()["items"]) == len(in_injectors) + 1

    new_tnvd = (await client.get("/catalog/new", params={"class": "tnvd"})).json()
    assert [i["id"] for i in new_tnvd] == [pump_id]
    assert (await client.get("/catalog/new", params={"class": "injectors"})).json() == []
    assert pump_id in {i["id"] for i in (await client.get("/catalog/new")).json()}


# ------------------------------------------------------------------------------------ права
async def test_class_endpoints_require_admin(
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    master_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    for headers in (customer_headers, master_headers, {}):
        assert (
            await client.post(f"{ADMIN}/classes/1/manufacturers/1", headers=headers)
        ).status_code in (401, 403)
        assert (
            await client.delete(f"{ADMIN}/classes/1/manufacturers/1", headers=headers)
        ).status_code in (401, 403)


async def test_same_type_name_in_two_classes_does_not_break_the_shop(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    """Slug типа уникален только внутри класса: фильтр по нему без класса давал ошибку 500."""
    slugs = []
    for name in ("Насосы", "Турбины"):
        body = {"name": name}
        created = await client.post("/admin/catalog/classes", json=body, headers=admin_headers)
        for kind in ("types", "actuators"):
            item = {"name": "Роторный", "class_id": created.json()["id"]}
            made = await client.post(f"/admin/catalog/{kind}", json=item, headers=admin_headers)
            slugs.append(made.json()["slug"])
    assert len(set(slugs)) == 1
    for param in ("type", "actuator"):
        response = await client.get("/catalog/injectors", params={param: slugs[0]})
        assert response.status_code == 200, param
