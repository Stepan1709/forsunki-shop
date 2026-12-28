"""Оплата при получении: выбор способа в корзине, страница заказа и раздел «Заказы» в админке."""

import re
import uuid

import httpx

from tests.conftest import csrf_of
from tests.fake_api import FakeApi


def _seed_order(api: FakeApi, method: str = "cash") -> str:
    order_id = str(uuid.uuid4())
    api.orders[order_id] = api._order(order_id, {1: 1}, method)
    return order_id


async def _cart_with_item(buyer: httpx.AsyncClient) -> tuple[str, str]:
    token = csrf_of((await buyer.get("/shop/bosch-0445110183-1")).text)
    await buyer.post(
        "/cart/add",
        data={"injector_id": "1", "quantity": "1"},
        headers={"HX-Request": "true", "X-CSRF-Token": token},
    )
    page = (await buyer.get("/cart")).text
    key = re.search(r'name="idem" value="([^"]+)"', page)
    assert key
    return token, key.group(1)


async def _cash_order(buyer: httpx.AsyncClient) -> str:
    token, key = await _cart_with_item(buyer)
    response = await buyer.post(
        "/checkout", data={"csrf_token": token, "idem": key, "payment_method": "cash"}
    )
    assert response.status_code == 303
    return str(response.headers["location"]).rsplit("/", 1)[-1]


# ------------------------------------------------------------------------------------ корзина
async def test_cart_offers_both_payment_methods(buyer: httpx.AsyncClient) -> None:
    await _cart_with_item(buyer)
    page = (await buyer.get("/cart")).text
    assert 'name="payment_method" value="online" checked' in page
    assert 'name="payment_method" value="cash"' in page
    assert "При получении" in page


async def test_online_checkout_sends_no_body(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    token, key = await _cart_with_item(buyer)
    await buyer.post("/checkout", data={"csrf_token": token, "idem": key})
    assert api.called("POST", "/orders")[-1].json is None  # онлайн-заказ как раньше


async def test_cash_checkout_sends_payment_method(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    await _cash_order(buyer)
    assert api.called("POST", "/orders")[-1].json == {"payment_method": "cash"}


async def test_unknown_payment_method_falls_back_to_online(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    token, key = await _cart_with_item(buyer)
    await buyer.post(
        "/checkout", data={"csrf_token": token, "idem": key, "payment_method": "bitcoin"}
    )
    assert api.called("POST", "/orders")[-1].json is None


# ------------------------------------------------------------------------------------ страница заказа
async def test_cash_order_page_has_no_payment_polling_or_payment_request(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    order_id = await _cash_order(buyer)
    page = (await buyer.get(f"/orders/{order_id}")).text
    assert "Оплата при получении" in page
    assert "Менеджер свяжется" in page
    assert f'hx-get="/orders/{order_id}/status"' not in page  # опрос статуса платежа не нужен
    assert "Перейти к оплате" not in page
    assert not api.called("GET", f"/orders/{order_id}/payment")  # платежа у провайдера нет
    assert f'action="/orders/{order_id}/cancel"' in page  # отменить заказ клиент может


async def test_online_order_page_still_polls(buyer: httpx.AsyncClient) -> None:
    token, key = await _cart_with_item(buyer)
    response = await buyer.post("/checkout", data={"csrf_token": token, "idem": key})
    location = str(response.headers["location"])
    page = (await buyer.get(location)).text
    assert f'hx-get="{location}/status"' in page


async def test_profile_marks_cash_orders(buyer: httpx.AsyncClient) -> None:
    await _cash_order(buyer)
    assert "при получении" in (await buyer.get("/profile")).text


# ------------------------------------------------------------------------------------ админка
async def test_admin_sees_order_list_and_detail_with_actions(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    order_id = _seed_order(api)
    listing = (await admin.get("/admin/orders")).text
    assert order_id[:8].upper() in listing
    page = (await admin.get(f"/admin/orders/{order_id}")).text
    assert f'action="/admin/orders/{order_id}/confirm-payment"' in page
    assert f'action="/admin/orders/{order_id}/extend"' in page


async def test_list_filter_is_passed_to_api(admin: httpx.AsyncClient, api: FakeApi) -> None:
    _seed_order(api)
    await admin.get("/admin/orders?method=cash&status=PENDING_PAYMENT")
    params = api.called("GET", "/admin/orders")[-1].params
    assert params["payment_method"] == "cash"
    assert params["status"] == "PENDING_PAYMENT"
    await admin.get(
        "/admin/orders?method=bitcoin&status=weird"
    )  # неизвестные значения не уходят в api
    params = api.called("GET", "/admin/orders")[-1].params
    assert "payment_method" not in params
    assert "status" not in params


async def test_confirm_and_extend_call_api(admin: httpx.AsyncClient, api: FakeApi) -> None:
    order_id = _seed_order(api)
    token = csrf_of((await admin.get(f"/admin/orders/{order_id}")).text)

    await admin.post(
        f"/admin/orders/{order_id}/extend", data={"csrf_token": token, "add_days": "5"}
    )
    assert api.called("POST", f"/admin/orders/{order_id}/extend")[-1].json == {"add_days": 5}

    await admin.post(
        f"/admin/orders/{order_id}/extend", data={"csrf_token": token, "until": "2026-12-20"}
    )
    until = api.called("POST", f"/admin/orders/{order_id}/extend")[-1].json["until"]
    assert until.startswith("2026-12-20T23:59")
    assert until.endswith("+03:00")  # конец выбранного дня по Москве

    response = await admin.post(
        f"/admin/orders/{order_id}/confirm-payment", data={"csrf_token": token}
    )
    assert response.status_code == 303
    assert api.called("POST", f"/admin/orders/{order_id}/confirm-payment")
    assert "Оплата подтверждена" in (await admin.get(f"/admin/orders/{order_id}")).text


async def test_extend_form_validation_does_not_call_api(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    order_id = _seed_order(api)
    token = csrf_of((await admin.get(f"/admin/orders/{order_id}")).text)
    for bad in (
        {"add_days": ""},
        {"add_days": "0"},
        {"add_days": "много"},
        {"add_days": "366"},
        {"until": "завтра"},
    ):
        await admin.post(f"/admin/orders/{order_id}/extend", data={"csrf_token": token, **bad})
    assert not api.called("POST", f"/admin/orders/{order_id}/extend")


async def test_api_refusal_is_shown_as_message(admin: httpx.AsyncClient, api: FakeApi) -> None:
    order_id = _seed_order(api)
    token = csrf_of((await admin.get(f"/admin/orders/{order_id}")).text)
    api.order_status = "EXPIRED"  # заказ успел истечь
    await admin.post(f"/admin/orders/{order_id}/confirm-payment", data={"csrf_token": token})
    assert "уже не ожидает оплаты" in (await admin.get(f"/admin/orders/{order_id}")).text


async def test_actions_hidden_for_paid_and_online_orders(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    order_id = _seed_order(api)
    api.order_status = "PAID"
    page = (await admin.get(f"/admin/orders/{order_id}")).text
    assert "confirm-payment" not in page
    assert "подтвердил" in page  # кто подтвердил: аудит
    online = _seed_order(api, method="online")
    api.order_status = "PENDING_PAYMENT"
    assert "confirm-payment" not in (await admin.get(f"/admin/orders/{online}")).text


# ------------------------------------------------------------------------------------ права
async def test_orders_section_requires_admin(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    order_id = _seed_order(api)
    token = csrf_of((await buyer.get("/profile")).text)
    assert (await buyer.get("/admin/orders")).status_code == 403
    assert (await buyer.get(f"/admin/orders/{order_id}")).status_code == 403
    for suffix in ("extend", "confirm-payment"):
        response = await buyer.post(
            f"/admin/orders/{order_id}/{suffix}", data={"csrf_token": token, "add_days": "1"}
        )
        assert response.status_code == 403
    assert not [c for c in api.calls if c.path.startswith("/admin/orders")]


async def test_master_can_open_orders(master: httpx.AsyncClient) -> None:
    """Мастер заказывает детали для ремонта: раздел «Заказы» ему открыт (см. test_staff_menu.py)."""
    assert (await master.get("/admin/orders")).status_code == 200


async def test_order_actions_require_csrf(admin: httpx.AsyncClient, api: FakeApi) -> None:
    order_id = _seed_order(api)
    for suffix in ("extend", "confirm-payment"):
        response = await admin.post(f"/admin/orders/{order_id}/{suffix}", data={"add_days": "1"})
        assert response.status_code == 403
