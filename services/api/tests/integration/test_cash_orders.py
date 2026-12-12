"""Оплата при получении: оформление, срок в днях, продление и ручное подтверждение оплаты администратором."""

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy import select, text

from app.core.config import Settings
from app.core.outbox import OutboxMessage
from app.modules.orders.models import Order
from app.modules.orders.service import OrderService
from app.modules.payments.gateway import PaymentRequest, ProviderEvent, ProviderPayment
from app.modules.payments.models import Payment
from tests.integration.test_orders import checkout, events, put_cart, stock


async def cash_order(
    client: httpx.AsyncClient, headers: dict[str, str], injector_id: int, qty: int = 2
) -> dict[str, Any]:
    await put_cart(client, headers, injector_id, qty)
    response = await client.post(
        "/orders",
        json={"payment_method": "cash"},
        headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


# ------------------------------------------------------------------------------------ оформление
async def test_cash_order_has_days_long_deadline_and_reserves_stock(
    app: FastAPI,
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    catalog: dict[str, int],
    infra_settings: Settings,
) -> None:
    before = await stock(app, catalog["bosch_new"])
    order = await cash_order(client, customer_headers, catalog["bosch_new"])

    assert order["payment_method"] == "cash"
    assert order["status"] == "PENDING_PAYMENT"
    lifetime = _dt(order["expires_at"]) - _dt(order["created_at"])
    assert timedelta(days=infra_settings.order_cash_ttl_days - 1) < lifetime
    assert lifetime <= timedelta(days=infra_settings.order_cash_ttl_days, minutes=1)
    assert await stock(app, catalog["bosch_new"]) == before - 2  # резерв как у онлайн-заказа


async def test_online_is_default_and_body_is_optional(
    client: httpx.AsyncClient, customer_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    await put_cart(client, customer_headers, catalog["bosch_new"], 1)
    order = (await checkout(client, customer_headers)).json()
    assert order["payment_method"] == "online"
    assert _dt(order["expires_at"]) - _dt(order["created_at"]) <= timedelta(hours=2)


async def test_cash_order_gets_no_expire_delay_message_and_no_payment(
    app: FastAPI,
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    order = await cash_order(client, customer_headers, catalog["bosch_new"])
    async with app.state.resources.session_factory() as session:
        delayed = await session.scalars(
            select(OutboxMessage).where(OutboxMessage.routing_key == "order.expire.delay")
        )
        assert order["id"] not in {m.payload["order_id"] for m in delayed}
    created = await events(app)
    assert "order.created" in created
    # событие несёт способ оплаты и срок: по ним воркер решает, создавать ли платёж и слать ли письмо
    async with app.state.resources.session_factory() as session:
        payload = (
            await session.scalars(
                select(OutboxMessage.payload).where(OutboxMessage.routing_key == "order.created")
            )
        ).first()
    assert payload is not None
    assert payload["payment_method"] == "cash"
    assert payload["expires_at"]


async def test_same_key_with_other_payment_method_is_rejected(
    client: httpx.AsyncClient, customer_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    await put_cart(client, customer_headers, catalog["bosch_new"], 1)
    key = str(uuid.uuid4())
    first = await client.post(
        "/orders",
        json={"payment_method": "cash"},
        headers={**customer_headers, "Idempotency-Key": key},
    )
    assert first.status_code == 201
    other = await client.post(
        "/orders", headers={**customer_headers, "Idempotency-Key": key}
    )  # тот же ключ, но онлайн
    assert other.status_code == 422
    replay = await client.post(
        "/orders",
        json={"payment_method": "cash"},
        headers={**customer_headers, "Idempotency-Key": key},
    )
    assert replay.status_code == 201
    assert replay.headers.get("Idempotent-Replayed") == "true"
    assert replay.json()["id"] == first.json()["id"]


async def test_unknown_payment_method_is_rejected(
    client: httpx.AsyncClient, customer_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    await put_cart(client, customer_headers, catalog["bosch_new"], 1)
    response = await client.post(
        "/orders",
        json={"payment_method": "bitcoin"},
        headers={**customer_headers, "Idempotency-Key": str(uuid.uuid4())},
    )
    assert response.status_code == 422


# ------------------------------------------------------------------------------------ подтверждение оплаты
async def test_admin_confirms_cash_payment_once(
    app: FastAPI,
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    admin_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    order = await cash_order(client, customer_headers, catalog["bosch_new"])
    url = f"/admin/orders/{order['id']}/confirm-payment"

    confirmed = await client.post(url, headers=admin_headers)

    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["status"] == "PAID"
    assert body["paid_at"]
    assert body["confirmed_by_email"]  # кто подтвердил: аудит
    assert "order.paid" in await events(app)

    again = await client.post(url, headers=admin_headers)  # повтор безопасен
    assert again.status_code == 200
    assert again.json()["status"] == "PAID"
    assert (await events(app)).count("order.paid") == 1  # событие не дублируется


async def test_online_order_cannot_be_confirmed_manually(
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    admin_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    await put_cart(client, customer_headers, catalog["bosch_new"], 1)
    order = (await checkout(client, customer_headers)).json()
    response = await client.post(
        f"/admin/orders/{order['id']}/confirm-payment", headers=admin_headers
    )
    assert response.status_code == 409  # онлайн-заказ оплачивается только через платёжный сервис


async def test_closed_order_cannot_be_confirmed(
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    admin_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    order = await cash_order(client, customer_headers, catalog["bosch_new"])
    await client.post(
        f"/orders/{order['id']}/cancel",
        headers={**customer_headers, "Idempotency-Key": str(uuid.uuid4())},
    )
    response = await client.post(
        f"/admin/orders/{order['id']}/confirm-payment", headers=admin_headers
    )
    assert response.status_code == 409


# ------------------------------------------------------------------------------------ продление
async def test_admin_extends_by_days_and_until_date(
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    admin_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    order = await cash_order(client, customer_headers, catalog["bosch_new"])
    base = _dt(order["expires_at"])

    plus = await client.post(
        f"/admin/orders/{order['id']}/extend", json={"add_days": 2}, headers=admin_headers
    )
    assert plus.status_code == 200, plus.text
    assert abs(_dt(plus.json()["expires_at"]) - (base + timedelta(days=2))) < timedelta(seconds=1)

    until = datetime.now(UTC) + timedelta(days=10)
    dated = await client.post(
        f"/admin/orders/{order['id']}/extend",
        json={"until": until.isoformat()},
        headers=admin_headers,
    )
    assert dated.status_code == 200
    assert abs(_dt(dated.json()["expires_at"]) - until) < timedelta(seconds=1)


async def test_extend_is_limited_and_validated(
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    admin_headers: dict[str, str],
    catalog: dict[str, int],
    infra_settings: Settings,
) -> None:
    order = await cash_order(client, customer_headers, catalog["bosch_new"])
    url = f"/admin/orders/{order['id']}/extend"
    too_far = datetime.now(UTC) + timedelta(days=infra_settings.order_cash_max_days + 1)
    assert (
        await client.post(url, json={"until": too_far.isoformat()}, headers=admin_headers)
    ).status_code == 422
    past = datetime.now(UTC) - timedelta(days=1)
    assert (
        await client.post(url, json={"until": past.isoformat()}, headers=admin_headers)
    ).status_code == 422
    assert (await client.post(url, json={}, headers=admin_headers)).status_code == 422
    both = {"add_days": 1, "until": too_far.isoformat()}
    assert (await client.post(url, json=both, headers=admin_headers)).status_code == 422
    assert (await client.post(url, json={"add_days": 0}, headers=admin_headers)).status_code == 422


async def test_online_order_cannot_be_extended(
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    admin_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    await put_cart(client, customer_headers, catalog["bosch_new"], 1)
    order = (await checkout(client, customer_headers)).json()
    response = await client.post(
        f"/admin/orders/{order['id']}/extend", json={"add_days": 1}, headers=admin_headers
    )
    assert response.status_code == 409


# ------------------------------------------------------------------------------------ истечение
async def _force_expiry(app: FastAPI, order_id: str, moment: datetime) -> None:
    async with app.state.resources.session_factory() as session:
        await session.execute(
            text("UPDATE orders SET expires_at = :t WHERE id = :id"),
            {"t": moment, "id": uuid.UUID(order_id)},
        )
        await session.commit()


async def test_expire_message_does_not_close_cash_order_before_its_deadline(
    app: FastAPI,
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    catalog: dict[str, int],
    infra_settings: Settings,
) -> None:
    order = await cash_order(client, customer_headers, catalog["bosch_new"])
    async with app.state.resources.session_factory() as session:
        service = OrderService(session, infra_settings, _NullEvents())
        assert await service.expire_if_pending(uuid.UUID(order["id"])) is False
        await session.commit()
    async with app.state.resources.session_factory() as session:
        row = await session.get(Order, uuid.UUID(order["id"]))
        assert row is not None
        assert row.status.value == "PENDING_PAYMENT"  # срок в днях ещё не вышел


async def test_cash_order_is_expired_after_its_deadline_and_stock_returns(
    app: FastAPI,
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    catalog: dict[str, int],
    infra_settings: Settings,
) -> None:
    before = await stock(app, catalog["bosch_new"])
    order = await cash_order(client, customer_headers, catalog["bosch_new"])
    await _force_expiry(app, order["id"], datetime.now(UTC) - timedelta(minutes=5))
    async with app.state.resources.session_factory() as session:
        service = OrderService(session, infra_settings, _NullEvents())
        assert await service.expire_if_pending(uuid.UUID(order["id"])) is True
        await session.commit()
    assert await stock(app, catalog["bosch_new"]) == before  # резерв вернулся


async def test_no_payment_row_for_cash_order(
    app: FastAPI,
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    catalog: dict[str, int],
    infra_settings: Settings,
) -> None:
    from app.modules.payments.service import PaymentService

    class NeverCalled:
        name = "never"

        async def create_payment(self, request: PaymentRequest) -> ProviderPayment:
            raise AssertionError(
                "у заказа с оплатой при получении платёж у провайдера не создаётся"
            )

        def verify_webhook(
            self, body: bytes, headers: Mapping[str, str], now: float
        ) -> ProviderEvent:
            raise AssertionError("webhook здесь не нужен")

    order = await cash_order(client, customer_headers, catalog["bosch_new"])
    async with app.state.resources.session_factory() as session:
        service = PaymentService(
            session,
            infra_settings,
            NeverCalled(),
            _NullEvents(),
        )
        assert await service.create_for_order(uuid.UUID(order["id"]), None) is None
        count = len(list(await session.scalars(select(Payment))))
    assert count == 0


# ------------------------------------------------------------------------------------ список и права
async def test_admin_lists_orders_with_filters(
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    admin_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    cash = await cash_order(client, customer_headers, catalog["bosch_new"], 1)
    await put_cart(client, customer_headers, catalog["denso_new"], 1)
    online = (await checkout(client, customer_headers)).json()

    everything = (await client.get("/admin/orders", headers=admin_headers)).json()
    ids = {o["id"] for o in everything["items"]}
    assert {cash["id"], online["id"]} <= ids
    assert all(o["user_email"] for o in everything["items"])

    only_cash = (
        await client.get("/admin/orders", params={"payment_method": "cash"}, headers=admin_headers)
    ).json()
    assert {o["payment_method"] for o in only_cash["items"]} == {"cash"}

    page = (await client.get("/admin/orders", params={"limit": 1}, headers=admin_headers)).json()
    assert len(page["items"]) == 1
    assert page["next_cursor"]


async def test_order_management_endpoints_are_closed_to_customers_and_guests(
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    order = await cash_order(client, customer_headers, catalog["bosch_new"], 1)
    oid = order["id"]
    for headers in (customer_headers, {}):
        assert (await client.get("/admin/orders", headers=headers)).status_code in (401, 403)
        assert (await client.get(f"/admin/orders/{oid}", headers=headers)).status_code in (401, 403)
        assert (
            await client.post(f"/admin/orders/{oid}/confirm-payment", headers=headers)
        ).status_code in (401, 403)
        assert (
            await client.post(f"/admin/orders/{oid}/extend", json={"add_days": 1}, headers=headers)
        ).status_code in (401, 403)


async def test_master_works_with_orders_like_an_admin(
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    master_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    """Мастер заказывает детали для ремонта, поэтому видит все заказы, продлевает срок и подтверждает оплату."""
    first = await cash_order(client, customer_headers, catalog["bosch_new"], 1)
    second = await cash_order(client, customer_headers, catalog["denso_new"], 1)
    listing = await client.get("/admin/orders", headers=master_headers)
    assert listing.status_code == 200
    assert {o["id"] for o in listing.json()["items"]} == {first["id"], second["id"]}
    assert (
        await client.get(f"/admin/orders/{first['id']}", headers=master_headers)
    ).status_code == 200

    extended = await client.post(
        f"/admin/orders/{first['id']}/extend", json={"add_days": 2}, headers=master_headers
    )
    assert extended.status_code == 200
    confirmed = await client.post(
        f"/admin/orders/{second['id']}/confirm-payment", headers=master_headers
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "PAID"
    assert (
        confirmed.json()["confirmed_by_email"] == "master@example.com"
    )  # кто подтвердил, записано


class _NullEvents:
    """Приёмник событий для проверок без outbox: нас интересуют статусы и остатки."""

    async def publish(self, key: str, payload: dict[str, Any]) -> None:
        return None
