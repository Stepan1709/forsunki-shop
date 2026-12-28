"""Цена при оплате при получении: строка в каталоге и на карточке, поле в форме товара, итоги в корзине."""

import re
from typing import Any

import httpx
import pytest

from tests.conftest import csrf_of
from tests.fake_api import INJECTORS, FakeApi

HTMX = {"HX-Request": "true"}
CASH_LINE = "При получении:"


def _form(**overrides: str) -> dict[str, str]:
    values = {
        "oem_number": "0 445 110 999",
        "title": "Форсунка тестовая",
        "manufacturer_id": "1",
        "class_id": "1",
        "type_id": "1",
        "condition": "new",
        "price": "45000",
        "cash_price": "43000",
        "stock": "3",
    }
    return {**values, **overrides}


# ------------------------------------------------------------------------------------ каталог
async def test_list_card_shows_cash_price_under_regular(client: httpx.AsyncClient) -> None:
    page = (await client.get("/shop")).text
    assert CASH_LINE in page
    assert "43" in page  # 43 000 ₽ у первой форсунки в тестовых данных
    assert page.index("45") < page.index(CASH_LINE)  # обычная цена выше строки «при получении»


async def test_card_shows_cash_price(client: httpx.AsyncClient) -> None:
    page = (await client.get("/shop/bosch-0445110183-1")).text
    assert "При оплате при получении" in page
    assert "наличными или переводом" in page


async def test_no_cash_line_without_separate_price(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(INJECTORS, 1, {**INJECTORS[1], "cash_price_kopecks": None})
    assert CASH_LINE not in (await client.get("/shop")).text
    assert "При оплате при получении" not in (await client.get("/shop/bosch-0445110183-1")).text


async def test_no_cash_line_when_prices_are_equal(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(INJECTORS, 1, {**INJECTORS[1], "cash_price_kopecks": 4_500_000})
    assert CASH_LINE not in (await client.get("/shop")).text  # «скидки» нет, строку не показываем


# ------------------------------------------------------------------------------------ корзина
async def _cart_page(buyer: httpx.AsyncClient, quantity: int = 2) -> str:
    token = csrf_of((await buyer.get("/shop/bosch-0445110183-1")).text)
    await buyer.post(
        "/cart/add",
        data={"injector_id": "1", "quantity": str(quantity)},
        headers={**HTMX, "X-CSRF-Token": token},
    )
    return (await buyer.get("/cart")).text


async def test_cart_shows_total_for_each_payment_method(buyer: httpx.AsyncClient) -> None:
    page = await _cart_page(buyer, 2)
    flat = re.sub(r"\s+", " ", page.replace("\xa0", " "))
    assert "Картой онлайн: 90 000,00 ₽" in flat  # 2 × 45 000
    assert "При получении: 86 000,00 ₽" in flat  # 2 × 43 000
    assert "выгода 4 000,00 ₽" in flat


async def test_cart_has_no_saving_note_without_cash_price(
    buyer: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(INJECTORS, 1, {**INJECTORS[1], "cash_price_kopecks": None})
    page = await _cart_page(buyer, 1)
    flat = re.sub(r"\s+", " ", page.replace("\xa0", " "))
    assert "При получении: 45 000,00 ₽" in flat  # итог тот же
    assert "выгода" not in flat


async def test_cash_order_total_is_the_cash_total(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    page = await _cart_page(buyer, 2)
    key = re.search(r'name="idem" value="([^"]+)"', page)
    assert key
    token = csrf_of(page)
    response = await buyer.post(
        "/checkout", data={"csrf_token": token, "idem": key.group(1), "payment_method": "cash"}
    )
    order = (await buyer.get(str(response.headers["location"]))).text
    flat = re.sub(r"\s+", " ", order.replace("\xa0", " "))
    assert "86 000,00 ₽" in flat  # итог заказа при получении
    assert "90 000,00 ₽" not in flat


# ------------------------------------------------------------------------------------ админка: форма товара
def _sent(api: FakeApi, method: str = "POST") -> dict[str, Any]:
    call = api.called(method, "/admin/catalog/injectors")[-1]
    body: dict[str, Any] = call.json
    return body


async def test_form_sends_cash_price_in_kopecks(admin: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await admin.get("/admin/products/new")).text)
    await admin.post("/admin/products", data={**_form(cash_price="43 000,50"), "csrf_token": token})
    assert _sent(api)["cash_price_kopecks"] == 4_300_050


async def test_empty_cash_price_is_sent_as_null_to_clear_it(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await admin.get("/admin/products/1")).text)
    await admin.post("/admin/products/1", data={**_form(cash_price=""), "csrf_token": token})
    assert api.called("PATCH", "/admin/catalog/injectors/1")[-1].json["cash_price_kopecks"] is None


async def test_edit_form_prefills_cash_price(admin: httpx.AsyncClient) -> None:
    page = (await admin.get("/admin/products/1")).text
    assert 'name="cash_price"' in page
    assert 'value="43000.00"' in page


@pytest.mark.parametrize(
    ("price", "cash", "message"),
    [
        ("45000", "много", "Введите цену в рублях"),
        ("45000", "46000", "не может быть выше обычной"),
    ],
)
async def test_form_validates_cash_price_before_calling_api(
    admin: httpx.AsyncClient, api: FakeApi, price: str, cash: str, message: str
) -> None:
    token = csrf_of((await admin.get("/admin/products/new")).text)
    response = await admin.post(
        "/admin/products", data={**_form(price=price, cash_price=cash), "csrf_token": token}
    )
    assert response.status_code == 422
    assert message in response.text
    assert not api.called("POST", "/admin/catalog/injectors")
