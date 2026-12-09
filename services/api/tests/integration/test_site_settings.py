"""Настройки сайта: переключатели способов оплаты, права, проверка при оформлении заказа."""

import uuid
from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy import text

from tests.integration.test_orders import put_cart, stock

ONLINE = "online_payment_enabled"
CASH = "cash_payment_enabled"
UNAVAILABLE = "Данный способ оплаты сейчас недоступен, пожалуйста, выберите другой."


async def switch(
    client: httpx.AsyncClient, headers: dict[str, str], key: str, value: bool
) -> httpx.Response:
    return await client.put(f"/admin/settings/{key}", json={"value": value}, headers=headers)


async def order(
    client: httpx.AsyncClient, headers: dict[str, str], method: str, key: str | None = None
) -> httpx.Response:
    body = {"payment_method": method} if method == "cash" else None
    return await client.post(
        "/orders", json=body, headers={**headers, "Idempotency-Key": key or str(uuid.uuid4())}
    )


# ------------------------------------------------------------------------------------ чтение
async def test_public_settings_are_open_to_everyone(client: httpx.AsyncClient) -> None:
    response = await client.get("/settings/public")
    assert response.status_code == 200
    assert response.json() == {ONLINE: True, CASH: True}  # в тестах оба включены


async def test_migration_default_is_online_off_cash_on(app: FastAPI) -> None:
    """Значения из миграции (до подмены тестовой фикстурой) и значения по умолчанию из кода совпадают."""
    from app.modules.site_settings.registry import SETTINGS

    assert SETTINGS[ONLINE].default is False
    assert SETTINGS[CASH].default is True


async def test_missing_rows_fall_back_to_code_defaults(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    async with app.state.resources.engine.begin() as conn:
        await conn.execute(text("DELETE FROM site_settings"))
    assert (await client.get("/settings/public")).json() == {ONLINE: False, CASH: True}


async def test_admin_lists_settings_with_titles(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    items = (await client.get("/admin/settings", headers=admin_headers)).json()
    assert [i["key"] for i in items] == [ONLINE, CASH]
    assert all(i["title"] and i["description"] for i in items)


# ------------------------------------------------------------------------------------ права
async def test_only_admin_can_read_or_change_settings(
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    master_headers: dict[str, str],
    customer_headers: dict[str, str],
) -> None:
    for headers in (master_headers, customer_headers):
        assert (await client.get("/admin/settings", headers=headers)).status_code == 403
        assert (await switch(client, headers, ONLINE, False)).status_code == 403
    assert (await client.get("/admin/settings")).status_code == 401
    assert (await client.put(f"/admin/settings/{ONLINE}", json={"value": False})).status_code == 401
    assert (await client.get("/settings/public")).json()[ONLINE] is True  # ничего не изменилось
    assert (await switch(client, admin_headers, ONLINE, False)).status_code == 200


# ------------------------------------------------------------------------------------ изменение
async def test_admin_switch_is_saved_with_author_and_time(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    response = await switch(client, admin_headers, ONLINE, False)
    assert response.status_code == 200
    body = response.json()
    assert body["value"] is False
    assert body["updated_by_email"] == "admin@example.com"
    assert body["updated_at"]
    assert (await client.get("/settings/public")).json() == {ONLINE: False, CASH: True}
    again = await switch(client, admin_headers, ONLINE, False)  # повтор безопасен
    assert again.status_code == 200
    assert (await switch(client, admin_headers, ONLINE, True)).json()["value"] is True


async def test_unknown_key_and_bad_body_are_rejected(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    assert (await switch(client, admin_headers, "no_such_setting", True)).status_code == 404
    bad = await client.put(
        f"/admin/settings/{ONLINE}", json={"value": "maybe"}, headers=admin_headers
    )
    assert bad.status_code == 422
    missing = await client.put(f"/admin/settings/{ONLINE}", json={}, headers=admin_headers)
    assert missing.status_code == 422


async def test_both_methods_can_be_switched_off(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    await switch(client, admin_headers, ONLINE, False)
    await switch(client, admin_headers, CASH, False)
    assert (await client.get("/settings/public")).json() == {ONLINE: False, CASH: False}


# ------------------------------------------------------------------------------------ оформление заказа
async def test_disabled_online_method_cannot_be_used_but_cash_can(
    app: FastAPI,
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    customer_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    await switch(client, admin_headers, ONLINE, False)
    await put_cart(client, customer_headers, catalog["bosch_new"], 2)
    before = await stock(app, catalog["bosch_new"])

    blocked = await order(client, customer_headers, "online")
    assert blocked.status_code == 409
    assert blocked.json()["detail"] == UNAVAILABLE
    assert await stock(app, catalog["bosch_new"]) == before  # ничего не зарезервировано

    allowed = await order(client, customer_headers, "cash")
    assert allowed.status_code == 201
    assert allowed.json()["payment_method"] == "cash"


async def test_disabled_cash_method_cannot_be_used(
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    customer_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    await switch(client, admin_headers, CASH, False)
    await put_cart(client, customer_headers, catalog["bosch_new"], 1)
    blocked = await order(client, customer_headers, "cash")
    assert (blocked.status_code, blocked.json()["detail"]) == (409, UNAVAILABLE)
    assert (await order(client, customer_headers, "online")).status_code == 201


async def test_both_off_closes_checkout_but_cart_still_works(
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    customer_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    await switch(client, admin_headers, ONLINE, False)
    await switch(client, admin_headers, CASH, False)
    await put_cart(client, customer_headers, catalog["bosch_new"], 1)  # корзина работает
    for method in ("online", "cash"):
        blocked = await order(client, customer_headers, method)
        assert blocked.status_code == 409
        assert "приостановлено" in blocked.json()["detail"]
    assert (await client.get("/cart", headers=customer_headers)).status_code == 200


async def test_replay_of_an_existing_order_works_after_the_method_is_disabled(
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    customer_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    await put_cart(client, customer_headers, catalog["bosch_new"], 1)
    key = str(uuid.uuid4())
    first = await order(client, customer_headers, "online", key)
    assert first.status_code == 201
    await switch(client, admin_headers, ONLINE, False)
    replay = await order(client, customer_headers, "online", key)
    assert replay.status_code == 201  # тот же ответ, а не отказ
    assert replay.headers["Idempotent-Replayed"] == "true"
    assert replay.json()["id"] == first.json()["id"]


async def test_existing_online_order_stays_payable_after_switch_off(
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    customer_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    await put_cart(client, customer_headers, catalog["bosch_new"], 1)
    created: dict[str, Any] = (await order(client, customer_headers, "online")).json()
    await switch(client, admin_headers, ONLINE, False)
    fetched = await client.get(f"/orders/{created['id']}", headers=customer_headers)
    assert fetched.status_code == 200
    assert fetched.json()["status"] == "PENDING_PAYMENT"
    cancel = await client.post(
        f"/orders/{created['id']}/cancel",
        headers={**customer_headers, "Idempotency-Key": str(uuid.uuid4())},
    )
    assert cancel.status_code == 200  # управление существующим заказом не затронуто
