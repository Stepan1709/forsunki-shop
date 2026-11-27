"""Цена при оплате при получении: поле товара, проверки, отображение в каталоге, итог корзины и заказа."""

import httpx
from fastapi import FastAPI

from tests.integration.test_cash_orders import cash_order
from tests.integration.test_orders import checkout, put_cart

PRICE = 4_500_000  # bosch_new в фикстуре catalog: 45 000 ₽


async def set_cash_price(
    client: httpx.AsyncClient, admin_headers: dict[str, str], injector_id: int, value: int | None
) -> httpx.Response:
    return await client.patch(
        f"/admin/catalog/injectors/{injector_id}",
        json={"cash_price_kopecks": value},
        headers=admin_headers,
    )


# ------------------------------------------------------------------------------------ поле товара
async def test_admin_sets_and_clears_cash_price(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    item = catalog["bosch_new"]
    assert (await client.get(f"/catalog/injectors/{item}")).json()["cash_price_kopecks"] is None

    saved = await set_cash_price(client, admin_headers, item, PRICE - 100_000)
    assert saved.status_code == 200, saved.text
    assert saved.json()["cash_price_kopecks"] == PRICE - 100_000

    card = (
        await client.get(f"/catalog/injectors/{item}")
    ).json()  # публичная карточка видит новую цену
    assert card["cash_price_kopecks"] == PRICE - 100_000
    listing = (await client.get("/catalog/injectors")).json()["items"]
    assert {i["id"]: i["cash_price_kopecks"] for i in listing}[item] == PRICE - 100_000

    cleared = await set_cash_price(client, admin_headers, item, None)  # null убирает отдельную цену
    assert cleared.status_code == 200
    assert cleared.json()["cash_price_kopecks"] is None


async def test_cash_price_cannot_exceed_regular_price(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    item = catalog["bosch_new"]
    assert (await set_cash_price(client, admin_headers, item, PRICE + 1)).status_code == 422
    assert (await set_cash_price(client, admin_headers, item, -1)).status_code == 422
    assert (
        await set_cash_price(client, admin_headers, item, PRICE)
    ).status_code == 200  # равная допустима

    # нельзя опустить обычную цену ниже цены за наличные
    lowered = await client.patch(
        f"/admin/catalog/injectors/{item}", json={"price_kopecks": PRICE - 1}, headers=admin_headers
    )
    assert lowered.status_code == 422
    assert (await client.get(f"/catalog/injectors/{item}")).json()["price_kopecks"] == PRICE


async def test_create_validates_cash_price(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    manufacturer = (await client.get("/catalog/manufacturers")).json()[0]["id"]
    body = {
        "oem_number": "CASH-001",
        "title": "Форсунка для проверки цены",
        "manufacturer_id": manufacturer,
        "class_id": 1,
        "type_id": 1,
        "condition": "new",
        "price_kopecks": 1_000_00,
        "stock": 3,
    }
    too_high = await client.post(
        "/admin/catalog/injectors",
        json={**body, "cash_price_kopecks": 2_000_00},
        headers=admin_headers,
    )
    assert too_high.status_code == 422
    created = await client.post(
        "/admin/catalog/injectors",
        json={**body, "cash_price_kopecks": 900_00},
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    assert created.json()["cash_price_kopecks"] == 900_00


async def test_only_admin_can_change_cash_price(
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    master_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    for headers in (customer_headers, master_headers):
        response = await set_cash_price(client, headers, catalog["bosch_new"], 1)
        assert response.status_code == 403


# ------------------------------------------------------------------------------------ корзина
async def test_cart_shows_both_totals(
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    admin_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    first, second = catalog["bosch_new"], catalog["denso_new"]
    await set_cash_price(client, admin_headers, first, PRICE - 200_000)  # у второго товара цены нет
    await put_cart(client, customer_headers, first, 2)
    await put_cart(client, customer_headers, second, 1)

    cart = (await client.get("/cart", headers=customer_headers)).json()
    lines = {line["injector_id"]: line for line in cart["items"]}

    assert lines[first]["unit_price_kopecks"] == PRICE
    assert lines[first]["cash_unit_price_kopecks"] == PRICE - 200_000
    assert lines[first]["cash_line_total_kopecks"] == 2 * (PRICE - 200_000)
    # без отдельной цены платят обычную
    assert lines[second]["cash_unit_price_kopecks"] == lines[second]["unit_price_kopecks"]
    assert cart["cash_total_kopecks"] == cart["total_kopecks"] - 2 * 200_000


# ------------------------------------------------------------------------------------ заказ
async def test_cash_order_is_charged_cash_prices_and_online_is_not(
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    admin_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    item = catalog["bosch_new"]
    await set_cash_price(client, admin_headers, item, PRICE - 200_000)

    cash = await cash_order(client, customer_headers, item, 2)
    assert cash["items"][0]["unit_price_kopecks"] == PRICE - 200_000
    assert cash["total_kopecks"] == 2 * (PRICE - 200_000)

    await put_cart(client, customer_headers, item, 2)
    online = (await checkout(client, customer_headers)).json()
    assert online["items"][0]["unit_price_kopecks"] == PRICE
    assert online["total_kopecks"] == 2 * PRICE


async def test_order_price_is_a_snapshot_when_cash_price_changes_later(
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    admin_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    item = catalog["bosch_new"]
    await set_cash_price(client, admin_headers, item, PRICE - 200_000)
    order = await cash_order(client, customer_headers, item, 1)

    await set_cash_price(client, admin_headers, item, PRICE - 500_000)
    again = (await client.get(f"/orders/{order['id']}", headers=customer_headers)).json()

    assert again["total_kopecks"] == PRICE - 200_000  # сумма оформленного заказа не меняется


async def test_cash_order_without_cash_price_uses_regular_price(
    client: httpx.AsyncClient, customer_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    order = await cash_order(client, customer_headers, catalog["denso_new"], 1)
    cart_price = order["items"][0]["unit_price_kopecks"]
    listing = (await client.get("/catalog/injectors")).json()["items"]
    regular = {i["id"]: i["price_kopecks"] for i in listing}[catalog["denso_new"]]
    assert cart_price == regular


async def test_cash_price_change_resets_catalog_cache(
    app: FastAPI,
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    item = catalog["bosch_new"]
    first = (await client.get(f"/catalog/injectors/{item}")).json()  # прогрев кэша
    assert first["cash_price_kopecks"] is None
    await set_cash_price(client, admin_headers, item, PRICE - 1)
    second = (await client.get(f"/catalog/injectors/{item}")).json()
    assert second["cash_price_kopecks"] == PRICE - 1  # версия кэша сброшена
