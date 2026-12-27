"""Раздел Telegram в профиле: кому виден, подключение по одноразовой ссылке, отключение."""

import httpx

from tests.conftest import csrf_of
from tests.fake_api import FakeApi


async def test_section_depends_on_role(admin: httpx.AsyncClient) -> None:
    page = (await admin.get("/profile")).text
    assert "Статистика и сбои" in page
    assert "Заказы и заявки" in page
    assert "/logs_on" in page  # сбои выключены: подсказываем, как вернуть
    assert 'action="/profile/telegram/stats/disconnect"' in page
    assert 'action="/profile/telegram/orders/connect"' in page


async def test_master_sees_only_orders_bot(master: httpx.AsyncClient) -> None:
    page = (await master.get("/profile")).text
    assert "Заказы и заявки" in page
    assert "Статистика и сбои" not in page


async def test_customer_has_no_section_and_no_access(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    page = (await buyer.get("/profile")).text
    assert 'id="telegram"' not in page
    assert not api.called("GET", "/telegram/bots")
    denied = await buyer.post(
        "/profile/telegram/orders/connect", data={"csrf_token": csrf_of(page)}
    )
    assert denied.status_code == 403


async def test_connect_shows_one_time_link(admin: httpx.AsyncClient) -> None:
    token = csrf_of((await admin.get("/profile")).text)
    page = await admin.post("/profile/telegram/orders/connect", data={"csrf_token": token})
    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-store"
    assert 'href="https://t.me/shop_orders_bot?start=one-time-code"' in page.text
    assert "noreferrer" in page.text
    assert "/start one-time-code" in page.text
    assert "10 минут" in page.text


async def test_unavailable_bot_and_broken_section(admin: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await admin.get("/profile")).text)
    api.orders_bot = None
    assert "Бот сейчас недоступен" in (await admin.get("/profile")).text
    response = await admin.post("/profile/telegram/orders/connect", data={"csrf_token": token})
    assert response.headers["location"] == "/profile#telegram"
    assert "Бот сейчас не работает" in (await admin.get("/profile")).text
    api.telegram_broken = True
    page = await admin.get("/profile")
    assert page.status_code == 200
    assert 'id="telegram"' not in page.text


async def test_disconnect_and_csrf(admin: httpx.AsyncClient, api: FakeApi) -> None:
    url = "/profile/telegram/stats/disconnect"
    assert (await admin.post(url)).status_code == 403
    token = csrf_of((await admin.get("/profile")).text)
    assert (await admin.post(url, data={"csrf_token": token})).status_code == 303
    assert api.called("DELETE", "/telegram/stats")
