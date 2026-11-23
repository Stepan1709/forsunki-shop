"""Проверка совпадений перед добавлением клиента вручную."""

import httpx

from tests.fake_api import CLIENT_ID, FakeApi


async def test_check_shows_existing_clients_and_unaccepted_requests(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    page = (await admin.get("/admin/repair/clients/new?check=916 123")).text
    assert api.called("GET", "/admin/repair/search")[-1].params == {"q": "916 123"}
    assert "Уже есть такие клиенты" in page
    assert f'href="/admin/repair/clients/{CLIENT_ID}"' in page
    assert "Есть заявки с сайта без ремонта" in page


async def test_check_without_matches_says_so(admin: httpx.AsyncClient, api: FakeApi) -> None:
    api.overrides["/admin/repair/search"] = lambda call: httpx.Response(
        200, json={"clients": [], "requests": [], "accounts": []}
    )
    page = (await admin.get("/admin/repair/clients/new?check=900 000")).text
    assert "Совпадений нет" in page


async def test_short_check_shows_hint_and_form_stays_available(admin: httpx.AsyncClient) -> None:
    page = (await admin.get("/admin/repair/clients/new?check=ab")).text
    assert "Введите не менее 3 символов" in page
    assert 'action="/admin/repair/clients"' in page


async def test_form_without_check_does_not_call_search(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    await admin.get("/admin/repair/clients/new")
    assert not api.called("GET", "/admin/repair/search")
