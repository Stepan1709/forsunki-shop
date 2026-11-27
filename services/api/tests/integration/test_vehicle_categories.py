"""Типы техники: управление списком админом, назначение форсункам, фильтр в магазине."""

from typing import Any

import httpx

CATS = "/admin/catalog/vehicle-categories"
ADMIN = "/admin/catalog/injectors"


async def add_category(
    client: httpx.AsyncClient, headers: dict[str, str], name: str
) -> dict[str, Any]:
    response = await client.post(CATS, json={"name": name}, headers=headers)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


async def public_names(client: httpx.AsyncClient) -> list[str]:
    return [c["name"] for c in (await client.get("/catalog/vehicle-categories")).json()]


async def assign(
    client: httpx.AsyncClient, headers: dict[str, str], injector_id: int, ids: list[int]
) -> httpx.Response:
    return await client.patch(
        f"{ADMIN}/{injector_id}", json={"vehicle_category_ids": ids}, headers=headers
    )


async def list_ids(client: httpx.AsyncClient, **params: Any) -> list[int]:
    response = await client.get("/catalog/injectors", params=params)
    assert response.status_code == 200, response.text
    return [i["id"] for i in response.json()["items"]]


# ------------------------------------------------------------------------------------ список типов
async def test_public_list_is_empty_then_follows_admin_order(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    assert await public_names(client) == []
    await add_category(client, admin_headers, "Легковые")
    await add_category(client, admin_headers, "Грузовые")
    assert await public_names(client) == ["Легковые", "Грузовые"]


async def test_admin_can_create_rename_move_and_delete(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    a = await add_category(client, admin_headers, "  Легковые  ")
    b = await add_category(client, admin_headers, "Грузовые")
    c = await add_category(client, admin_headers, "Автобусы")
    assert a["name"] == "Легковые"  # лишние пробелы убраны
    assert [a["position"], b["position"], c["position"]] == [1, 2, 3]

    renamed = await client.patch(
        f"{CATS}/{b['id']}", json={"name": "Грузовики"}, headers=admin_headers
    )
    assert renamed.status_code == 204
    assert await public_names(client) == ["Легковые", "Грузовики", "Автобусы"]

    move = await client.post(
        f"{CATS}/{c['id']}/move", params={"direction": "up"}, headers=admin_headers
    )
    assert move.status_code == 204
    assert await public_names(client) == ["Легковые", "Автобусы", "Грузовики"]
    # На краях списка ничего не меняется и это не ошибка.
    for item, direction in ((a, "up"), (b, "down")):
        edge = await client.post(
            f"{CATS}/{item['id']}/move", params={"direction": direction}, headers=admin_headers
        )
        assert edge.status_code == 204
    assert await public_names(client) == ["Легковые", "Автобусы", "Грузовики"]

    assert (await client.delete(f"{CATS}/{a['id']}", headers=admin_headers)).status_code == 204
    assert await public_names(client) == ["Автобусы", "Грузовики"]


async def test_duplicate_names_are_rejected_ignoring_case(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    first = await add_category(client, admin_headers, "Грузовые")
    second = await add_category(client, admin_headers, "Автобусы")
    dup = await client.post(CATS, json={"name": "грузовые"}, headers=admin_headers)
    assert dup.status_code == 409
    clash = await client.patch(
        f"{CATS}/{second['id']}", json={"name": "ГРУЗОВЫЕ"}, headers=admin_headers
    )
    assert clash.status_code == 409
    # Переименование в то же самое (с другим регистром) самого себя допустимо.
    same = await client.patch(
        f"{CATS}/{first['id']}", json={"name": "ГРУЗОВЫЕ"}, headers=admin_headers
    )
    assert same.status_code == 204
    assert await public_names(client) == ["ГРУЗОВЫЕ", "Автобусы"]


async def test_category_validation_and_missing_ids(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    assert (await client.post(CATS, json={"name": "а"}, headers=admin_headers)).status_code == 422
    assert (
        await client.post(CATS, json={"name": "я" * 101}, headers=admin_headers)
    ).status_code == 422
    for method, url, body in (
        ("PATCH", f"{CATS}/999", {"name": "Новый тип"}),
        ("DELETE", f"{CATS}/999", None),
        ("POST", f"{CATS}/999/move?direction=up", None),
    ):
        response = await client.request(method, url, json=body, headers=admin_headers)
        assert response.status_code == 404, (method, url)
    bad = await client.post(f"{CATS}/1/move", params={"direction": "left"}, headers=admin_headers)
    assert bad.status_code == 422


async def test_category_endpoints_require_admin(
    client: httpx.AsyncClient, customer_headers: dict[str, str]
) -> None:
    calls = [
        ("GET", CATS, None),
        ("POST", CATS, {"name": "Тип"}),
        ("PATCH", f"{CATS}/1", {"name": "Тип"}),
        ("DELETE", f"{CATS}/1", None),
        ("POST", f"{CATS}/1/move?direction=up", None),
    ]
    for method, url, body in calls:
        assert (await client.request(method, url, json=body)).status_code == 401, (method, url)
        denied = await client.request(method, url, json=body, headers=customer_headers)
        assert denied.status_code == 403, (method, url)


# ------------------------------------------------------------------------------------ назначение товарам
async def test_injector_can_have_several_categories_and_they_are_shown(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    cars = await add_category(client, admin_headers, "Легковые")
    vans = await add_category(client, admin_headers, "Лёгкие коммерческие")
    injector_id = catalog["bosch_new"]

    response = await assign(
        client, admin_headers, injector_id, [vans["id"], cars["id"], cars["id"]]
    )

    assert response.status_code == 200, response.text
    # Повтор id убран, порядок как в списке типов, а не как прислали.
    assert [c["name"] for c in response.json()["vehicle_categories"]] == [
        "Легковые",
        "Лёгкие коммерческие",
    ]
    public = (await client.get(f"/catalog/injectors/{injector_id}")).json()
    assert [c["id"] for c in public["vehicle_categories"]] == [cars["id"], vans["id"]]
    listed = {i["id"]: i for i in (await client.get("/catalog/injectors")).json()["items"]}
    assert len(listed[injector_id]["vehicle_categories"]) == 2
    assert listed[catalog["denso_new"]]["vehicle_categories"] == []


async def test_update_without_categories_keeps_them_and_empty_list_clears(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    cars = await add_category(client, admin_headers, "Легковые")
    injector_id = catalog["bosch_new"]
    await assign(client, admin_headers, injector_id, [cars["id"]])

    kept = await client.patch(f"{ADMIN}/{injector_id}", json={"stock": 9}, headers=admin_headers)
    assert [c["id"] for c in kept.json()["vehicle_categories"]] == [cars["id"]]

    cleared = await assign(client, admin_headers, injector_id, [])
    assert cleared.json()["vehicle_categories"] == []
    assert (await client.get(f"/catalog/injectors/{injector_id}")).json()[
        "vehicle_categories"
    ] == []


async def test_unknown_category_id_is_rejected_on_create_and_update(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    cars = await add_category(client, admin_headers, "Легковые")
    injector_id = catalog["bosch_new"]
    assert (await assign(client, admin_headers, injector_id, [cars["id"], 9999])).status_code == 422
    manufacturer = (await client.get("/catalog/manufacturers")).json()[0]["id"]
    body = {
        "oem_number": "CAT-0001",
        "title": "С типом техники",
        "manufacturer_id": manufacturer,
        "class_id": 1,
        "type_id": 1,
        "condition": "new",
        "price_kopecks": 1000,
        "stock": 1,
    }
    unknown = await client.post(
        ADMIN, json={**body, "vehicle_category_ids": [9999]}, headers=admin_headers
    )
    assert unknown.status_code == 422
    created = await client.post(
        ADMIN, json={**body, "vehicle_category_ids": [cars["id"]]}, headers=admin_headers
    )
    assert created.status_code == 201
    assert [c["id"] for c in created.json()["vehicle_categories"]] == [cars["id"]]
    # Ошибка не оставила частично применённых изменений.
    assert (await client.get(f"/catalog/injectors/{injector_id}")).json()[
        "vehicle_categories"
    ] == []


# ------------------------------------------------------------------------------------ фильтр
async def test_filter_by_one_or_several_categories(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    cars = await add_category(client, admin_headers, "Легковые")
    trucks = await add_category(client, admin_headers, "Грузовые")
    buses = await add_category(client, admin_headers, "Автобусы")
    await assign(client, admin_headers, catalog["bosch_new"], [cars["id"]])
    await assign(client, admin_headers, catalog["denso_new"], [cars["id"], trucks["id"]])
    await assign(client, admin_headers, catalog["bosch_pd"], [trucks["id"]])

    assert await list_ids(client, vehicle=[cars["id"]]) == [
        catalog["bosch_new"],
        catalog["denso_new"],
    ]
    assert await list_ids(client, vehicle=[trucks["id"]]) == [
        catalog["denso_new"],
        catalog["bosch_pd"],
    ]
    # Несколько значений: подходит ЛЮБОЕ из них, без повторов товара.
    assert await list_ids(client, vehicle=[cars["id"], trucks["id"]]) == [
        catalog["bosch_new"],
        catalog["denso_new"],
        catalog["bosch_pd"],
    ]
    assert await list_ids(client, vehicle=[buses["id"]]) == []
    assert await list_ids(client, vehicle=[9999]) == []
    # Сочетается с остальными фильтрами.
    assert await list_ids(client, vehicle=[trucks["id"]], type="pump_injector") == [
        catalog["bosch_pd"]
    ]
    # Без фильтра видны все (в том числе без типа техники).
    assert len(await list_ids(client)) == 4


async def test_filter_results_are_not_mixed_up_by_the_cache(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    cars = await add_category(client, admin_headers, "Легковые")
    trucks = await add_category(client, admin_headers, "Грузовые")
    await assign(client, admin_headers, catalog["bosch_new"], [cars["id"]])
    await assign(client, admin_headers, catalog["denso_new"], [trucks["id"]])
    for _ in range(2):  # второй проход идёт из кэша
        assert await list_ids(client, vehicle=[cars["id"]]) == [catalog["bosch_new"]]
        assert await list_ids(client, vehicle=[trucks["id"]]) == [catalog["denso_new"]]
        assert await list_ids(client, vehicle=[trucks["id"], cars["id"]]) == [
            catalog["bosch_new"],
            catalog["denso_new"],
        ]


async def test_non_integer_filter_value_is_validation_error(client: httpx.AsyncClient) -> None:
    assert (await client.get("/catalog/injectors", params={"vehicle": "абв"})).status_code == 422


# ------------------------------------------------------------------------------------ последствия правок списка
async def test_deleting_a_category_removes_it_from_injectors_but_keeps_them(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    cars = await add_category(client, admin_headers, "Легковые")
    trucks = await add_category(client, admin_headers, "Грузовые")
    injector_id = catalog["bosch_new"]
    await assign(client, admin_headers, injector_id, [cars["id"], trucks["id"]])
    assert (
        len((await client.get(f"/catalog/injectors/{injector_id}")).json()["vehicle_categories"])
        == 2
    )

    await client.delete(f"{CATS}/{trucks['id']}", headers=admin_headers)

    card = (await client.get(f"/catalog/injectors/{injector_id}")).json()  # кэш сброшен
    assert [c["name"] for c in card["vehicle_categories"]] == ["Легковые"]
    assert injector_id in await list_ids(client)  # сама форсунка на месте
    assert await list_ids(client, vehicle=[trucks["id"]]) == []


async def test_renaming_is_visible_in_cached_cards_and_counts_are_reported(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    cars = await add_category(client, admin_headers, "Легковые")
    await assign(client, admin_headers, catalog["bosch_new"], [cars["id"]])
    await assign(client, admin_headers, catalog["denso_new"], [cars["id"]])
    url = f"/catalog/injectors/{catalog['bosch_new']}"
    assert (await client.get(url)).json()["vehicle_categories"][0]["name"] == "Легковые"  # в кэше

    await client.patch(
        f"{CATS}/{cars['id']}", json={"name": "Легковые авто"}, headers=admin_headers
    )

    assert (await client.get(url)).json()["vehicle_categories"][0]["name"] == "Легковые авто"
    admin_list = (await client.get(CATS, headers=admin_headers)).json()
    assert [(c["name"], c["injectors_count"]) for c in admin_list] == [("Легковые авто", 2)]
