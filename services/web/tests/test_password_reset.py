"""Страницы восстановления пароля."""

import httpx
import pytest

from tests.conftest import csrf_of, login
from tests.fake_api import FakeApi

NEW = {"password": "new-password", "password2": "new-password"}


async def open_link(client: httpx.AsyncClient, token: str) -> str:
    """Открывает ссылку из письма и возвращает страницу с формой."""
    opened = await client.get(f"/reset-password?token={token}")
    assert (opened.status_code, opened.headers["location"]) == (303, "/reset-password")
    return (await client.get("/reset-password")).text


async def test_login_page_offers_reset(client: httpx.AsyncClient) -> None:
    assert 'href="/forgot-password"' in (await client.get("/login")).text


async def test_request_answers_the_same_for_any_address(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await client.get("/forgot-password")).text)
    data = {"csrf_token": token, "email": " nobody@example.com "}
    page = (await client.post("/forgot-password", data=data)).text
    assert "Если аккаунт с почтой" in page
    assert api.called("POST", "/auth/password/forgot")[-1].json == {"email": "nobody@example.com"}


@pytest.mark.parametrize(("status", "text"), [(422, "Проверьте адрес"), (429, "Попробуйте ещё")])
async def test_request_errors(
    client: httpx.AsyncClient, api: FakeApi, status: int, text: str
) -> None:
    token = csrf_of((await client.get("/forgot-password")).text)
    api.reset_error = (status, "x")
    response = await client.post("/forgot-password", data={"csrf_token": token, "email": "a@b"})
    assert response.status_code == status
    assert text in response.text


async def test_key_leaves_the_address_and_never_gets_into_the_page(
    client: httpx.AsyncClient,
) -> None:
    page = await open_link(client, "good-key")
    assert "good-key" not in page
    assert "noindex" in page
    assert 'autocomplete="new-password"' in page


async def test_new_password_signs_out_and_leads_to_login(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    await login(client)
    token = csrf_of(await open_link(client, "good-key"))
    response = await client.post("/reset-password", data={"csrf_token": token, **NEW})
    assert response.headers["location"] == "/login"
    assert api.called("POST", "/auth/password/reset")[-1].json == {
        "token": "good-key",
        "password": "new-password",
    }
    assert "Пароль изменён" in (await client.get("/login")).text  # страница входа, а не «уже вошли»
    assert (await client.get("/reset-password")).headers["location"] == "/forgot-password"


async def test_mistakes_keep_the_link(client: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of(await open_link(client, "good-key"))
    differ = {"csrf_token": token, "password": "new-password", "password2": "other"}
    assert "не совпадают" in (await client.post("/reset-password", data=differ)).text
    short = {"csrf_token": token, "password": "123", "password2": "123"}
    assert "от 8 до 128" in (await client.post("/reset-password", data=short)).text
    assert (
        await client.post("/reset-password", data={"csrf_token": token, **NEW})
    ).status_code == 303


async def test_used_link_offers_a_new_one(client: httpx.AsyncClient) -> None:
    token = csrf_of(await open_link(client, "old-key"))
    response = await client.post("/reset-password", data={"csrf_token": token, **NEW})
    assert response.status_code == 409
    assert "Запросите новую" in response.text
    assert 'action="/forgot-password"' in response.text


async def test_without_a_link_there_is_nothing_to_reset(client: httpx.AsyncClient) -> None:
    assert (await client.get("/reset-password")).headers["location"] == "/forgot-password"
