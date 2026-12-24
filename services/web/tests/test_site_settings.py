"""Настройки сайта: страница в «Расширении», переключатели способов оплаты в корзине."""

import re

import httpx

from tests.conftest import csrf_of
from tests.fake_api import FakeApi
from tests.test_cash_orders import _cart_with_item

UNAVAILABLE = "Данный способ оплаты сейчас недоступен, пожалуйста, выберите другой."


async def cart_page(buyer: httpx.AsyncClient) -> str:
    await _cart_with_item(buyer)  # в корзине есть товар, иначе способов оплаты на странице нет
    return (await buyer.get("/cart")).text


def radio(page: str, value: str) -> str:
    found = re.search(rf'<input type="radio" name="payment_method" value="{value}"[^>]*>', page)
    assert found, value
    return found.group(0)


# ------------------------------------------------------------------------------------ страница настроек
async def test_hub_has_settings_card_first(admin: httpx.AsyncClient) -> None:
    page = (await admin.get("/admin/extensions")).text
    assert 'href="/admin/extensions/settings"' in page
    settings_card = page.index('<a href="/admin/extensions/settings"')
    assert settings_card < page.index('href="/admin/categories"')  # раньше «Типов техники»
    assert settings_card < page.index('href="/admin/extensions/classes"')


async def test_settings_page_shows_switches_and_state(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    api.settings["online_payment_enabled"] = False
    page = (await admin.get("/admin/extensions/settings")).text
    assert "Оплата картой онлайн" in page
    assert "Оплата при получении" in page
    assert page.count('data-state="off"') == 1
    assert page.count('data-state="on"') == 1
    assert "Включить" in page
    assert "Выключить" in page


async def test_master_cannot_open_or_change_settings(
    master: httpx.AsyncClient, api: FakeApi
) -> None:
    assert (await master.get("/admin/extensions/settings")).status_code == 403
    token = csrf_of((await master.get("/profile")).text)
    denied = await master.post(
        "/admin/extensions/settings/online_payment_enabled",
        data={"csrf_token": token, "value": "off"},
    )
    assert denied.status_code == 403
    assert not api.called("PUT", "/admin/settings/online_payment_enabled")


async def test_customer_cannot_open_or_change_settings(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    assert (await buyer.get("/admin/extensions/settings")).status_code == 403
    token = csrf_of((await buyer.get("/profile")).text)
    denied = await buyer.post(
        "/admin/extensions/settings/online_payment_enabled",
        data={"csrf_token": token, "value": "off"},
    )
    assert denied.status_code == 403
    assert api.settings["online_payment_enabled"] is True


async def test_guest_goes_to_login(client: httpx.AsyncClient) -> None:
    assert (await client.get("/admin/extensions/settings")).status_code == 303


async def test_switch_goes_to_api_and_returns_to_the_page(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await admin.get("/admin/extensions/settings")).text)
    response = await admin.post(
        "/admin/extensions/settings/online_payment_enabled",
        data={"csrf_token": token, "value": "off"},
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/extensions/settings"
    assert api.called("PUT", "/admin/settings/online_payment_enabled")[-1].json == {"value": False}
    assert "выключено" in (await admin.get("/admin/extensions/settings")).text
    await admin.post(
        "/admin/extensions/settings/online_payment_enabled",
        data={"csrf_token": token, "value": "on"},
    )
    assert api.settings["online_payment_enabled"] is True


async def test_unknown_setting_shows_error_and_needs_csrf(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await admin.get("/admin/extensions/settings")).text)
    await admin.post("/admin/extensions/settings/nope", data={"csrf_token": token, "value": "on"})
    assert "Такой настройки нет" in (await admin.get("/admin/extensions/settings")).text
    forged = await admin.post(
        "/admin/extensions/settings/online_payment_enabled", data={"value": "off"}
    )
    assert forged.status_code == 403
    assert api.settings["online_payment_enabled"] is True


async def test_settings_page_is_not_taken_for_a_dictionary(admin: httpx.AsyncClient) -> None:
    assert (await admin.get("/admin/extensions/settings")).status_code == 200
    assert (await admin.get("/admin/extensions/classes")).status_code == 200


# ------------------------------------------------------------------------------------ корзина
async def test_both_methods_available_by_default(buyer: httpx.AsyncClient) -> None:
    page = await cart_page(buyer)
    assert "checked" in radio(page, "online")
    assert "disabled" not in radio(page, "online")
    assert "disabled" not in radio(page, "cash")
    assert UNAVAILABLE not in page


async def test_online_off_disables_it_and_preselects_cash(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    api.settings["online_payment_enabled"] = False
    page = await cart_page(buyer)
    assert "disabled" in radio(page, "online")
    assert "checked" not in radio(page, "online")
    assert "checked" in radio(page, "cash")  # единственный доступный выбран сам
    assert page.count(UNAVAILABLE) == 1
    assert "Итого при получении" in page


async def test_cash_off_disables_it(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    api.settings["cash_payment_enabled"] = False
    page = await cart_page(buyer)
    assert "disabled" in radio(page, "cash")
    assert "checked" in radio(page, "online")
    assert page.count(UNAVAILABLE) == 1


async def test_both_off_closes_checkout(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    api.settings.update(online_payment_enabled=False, cash_payment_enabled=False)
    page = await cart_page(buyer)
    assert "Оформление заказов временно приостановлено" in page
    assert 'name="payment_method"' not in page
    assert re.search(r'<button class="btn-primary mt-5 w-full" type="submit" disabled>', page)
    assert 'href="/shop"' in page  # каталог доступен


async def test_cart_survives_settings_failure(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    from httpx import Response

    api.overrides["/settings/public"] = lambda call: Response(500, json={"detail": "boom"})
    page = await cart_page(buyer)
    assert "disabled" not in radio(page, "online")  # не знаем состояния: решит api при оформлении


async def test_checkout_error_from_api_is_shown_in_cart(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    from httpx import Response

    token = csrf_of(await cart_page(buyer))
    api.overrides["/orders"] = lambda call: Response(
        409, json={"title": "Конфликт", "status": 409, "detail": UNAVAILABLE}
    )
    response = await buyer.post(
        "/checkout", data={"csrf_token": token, "idem": "x", "payment_method": "online"}
    )
    assert response.status_code == 409
    assert UNAVAILABLE in response.text
