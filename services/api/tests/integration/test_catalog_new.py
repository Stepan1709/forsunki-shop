"""Новинки: отметка администратором, публичный список /catalog/new, порядок, лимит и кэш."""

from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy import text

ADMIN = "/admin/catalog/injectors"


async def mark(
    client: httpx.AsyncClient, headers: dict[str, str], injector_id: int, value: bool
) -> httpx.Response:
    return await client.patch(f"{ADMIN}/{injector_id}", json={"is_new": value}, headers=headers)


async def new_ids(client: httpx.AsyncClient) -> list[int]:
    response = await client.get("/catalog/new")
    assert response.status_code == 200, response.text
    return [i["id"] for i in response.json()]


async def new_at(app: FastAPI, injector_id: int) -> object:
    async with app.state.resources.engine.connect() as conn:
        row = await conn.execute(
            text("SELECT new_at FROM injectors WHERE id = :i"), {"i": injector_id}
        )
        return row.scalar_one()


async def create(
    client: httpx.AsyncClient, headers: dict[str, str], n: int, **extra: Any
) -> dict[str, Any]:
    manufacturer = (await client.get("/catalog/manufacturers")).json()[0]["id"]
    body = {
        "oem_number": f"NEW-{n:04d}",
        "title": f"Новинка {n}",
        "manufacturer_id": manufacturer,
        "class_id": 1,
        "type_id": 1,
        "condition": "new",
        "price_kopecks": 100_000,
        "stock": 3,
        **extra,
    }
    response = await client.post(ADMIN, json=body, headers=headers)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


# ------------------------------------------------------------------------------------ публичный список
async def test_no_new_items_by_default(client: httpx.AsyncClient, catalog: dict[str, int]) -> None:
    assert await new_ids(client) == []
    listed = (await client.get("/catalog/injectors")).json()["items"]
    assert all(item["is_new"] is False for item in listed)
    assert (await client.get(f"/catalog/injectors/{catalog['bosch_new']}")).json()[
        "is_new"
    ] is False


async def test_marking_adds_item_and_unmarking_removes_it(
    client: httpx.AsyncClient, catalog: dict[str, int], admin_headers: dict[str, str]
) -> None:
    injector_id = catalog["bosch_new"]
    assert await new_ids(client) == []  # список в кэше (пустой)

    response = await mark(client, admin_headers, injector_id, True)
    assert response.status_code == 200
    assert response.json()["is_new"] is True

    assert await new_ids(client) == [injector_id]  # кэш сброшен
    card = (await client.get(f"/catalog/injectors/{injector_id}")).json()
    assert card["is_new"] is True
    listed = {i["id"]: i for i in (await client.get("/catalog/injectors")).json()["items"]}
    assert listed[injector_id]["is_new"] is True
    assert listed[catalog["denso_new"]]["is_new"] is False  # у остальных отметки нет

    await mark(client, admin_headers, injector_id, False)
    assert await new_ids(client) == []
    assert (await client.get(f"/catalog/injectors/{injector_id}")).json()["is_new"] is False


async def test_recently_marked_item_goes_first(
    client: httpx.AsyncClient, catalog: dict[str, int], admin_headers: dict[str, str]
) -> None:
    first, second, third = catalog["bosch_new"], catalog["denso_new"], catalog["bosch_pd"]
    for injector_id in (first, second, third):
        await mark(client, admin_headers, injector_id, True)
    assert await new_ids(client) == [third, second, first]


async def test_saving_again_with_the_mark_does_not_move_the_item(
    app: FastAPI,
    client: httpx.AsyncClient,
    catalog: dict[str, int],
    admin_headers: dict[str, str],
) -> None:
    first, second = catalog["bosch_new"], catalog["denso_new"]
    await mark(client, admin_headers, first, True)
    await mark(client, admin_headers, second, True)
    stamp = await new_at(app, first)

    # Повторная отметка и правка других полей не должны «подбрасывать» товар наверх блока.
    await mark(client, admin_headers, first, True)
    await client.patch(f"{ADMIN}/{first}", json={"stock": 9}, headers=admin_headers)

    assert await new_at(app, first) == stamp
    assert await new_ids(client) == [second, first]


async def test_hidden_items_are_not_shown_as_new(
    client: httpx.AsyncClient, catalog: dict[str, int], admin_headers: dict[str, str]
) -> None:
    injector_id = catalog["bosch_new"]
    await mark(client, admin_headers, injector_id, True)
    await client.patch(f"{ADMIN}/{injector_id}", json={"is_active": False}, headers=admin_headers)
    assert await new_ids(client) == []
    # Отметка сохраняется: после возврата в продажу товар снова в блоке.
    await client.patch(f"{ADMIN}/{injector_id}", json={"is_active": True}, headers=admin_headers)
    assert await new_ids(client) == [injector_id]


async def test_new_list_is_limited_to_eight_newest(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    created = [await create(client, admin_headers, n, is_new=True) for n in range(10)]
    ids = await new_ids(client)
    assert len(ids) == 8
    assert ids == [c["id"] for c in reversed(created)][:8]  # самые недавние


async def test_create_with_the_mark_and_without(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    plain = await create(client, admin_headers, 1)
    marked = await create(client, admin_headers, 2, is_new=True)
    assert plain["is_new"] is False
    assert marked["is_new"] is True
    assert await new_ids(client) == [marked["id"]]


async def test_new_list_is_served_from_cache_and_has_images_and_flag(
    client: httpx.AsyncClient, catalog: dict[str, int], admin_headers: dict[str, str]
) -> None:
    await mark(client, admin_headers, catalog["bosch_new"], True)
    first = await client.get("/catalog/new")
    second = await client.get("/catalog/new")
    assert first.headers["x-cache"] == "MISS"
    assert second.headers["x-cache"] == "HIT"
    item = second.json()[0]
    assert item["is_new"] is True
    assert "image_url" in item
    assert item["manufacturer"]["slug"] == "bosch"


async def test_only_admin_can_mark_new(
    client: httpx.AsyncClient, catalog: dict[str, int], customer_headers: dict[str, str]
) -> None:
    path = f"{ADMIN}/{catalog['bosch_new']}"
    assert (await client.patch(path, json={"is_new": True})).status_code == 401
    assert (
        await client.patch(path, json={"is_new": True}, headers=customer_headers)
    ).status_code == 403
    assert await new_ids(client) == []


async def test_new_flag_in_admin_list_and_card(
    client: httpx.AsyncClient, catalog: dict[str, int], admin_headers: dict[str, str]
) -> None:
    injector_id = catalog["bosch_new"]
    await mark(client, admin_headers, injector_id, True)
    card = (await client.get(f"{ADMIN}/{injector_id}", headers=admin_headers)).json()
    assert card["is_new"] is True
    listed = (await client.get(ADMIN, headers=admin_headers)).json()["items"]
    assert {i["id"]: i["is_new"] for i in listed}[injector_id] is True
