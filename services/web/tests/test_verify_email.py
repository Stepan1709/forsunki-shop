"""Страница подтверждения почты и то, что без него закрыто."""

import httpx
import pytest

from tests.conftest import csrf_of, get_token, login
from tests.fake_api import USERS, FakeApi

EMAIL = "newcomer@example.com"
PAGE = "/verify-email"


@pytest.fixture(autouse=True)
def _forget_users() -> object:
    known = dict(USERS)
    yield
    USERS.clear()
    USERS.update(known)


async def register(client: httpx.AsyncClient) -> httpx.Response:
    token = await get_token(client)
    return await client.post(
        "/register",
        data={
            "csrf_token": token,
            "email": EMAIL,
            "password": "pass-12345",
            "password2": "pass-12345",
            "consent": "on",
        },
    )


async def test_registration_leads_to_the_code(client: httpx.AsyncClient) -> None:
    response = await register(client)
    assert (response.status_code, response.headers["location"]) == (303, PAGE)
    page = (await client.get(PAGE)).text
    assert EMAIL in page
    assert 'autocomplete="one-time-code"' in page
    assert page.index("Проверьте папку «Спам»") < page.index("Подтвердить</button>")  # на виду
    assert "noindex" in page


async def test_code_opens_checkout(client: httpx.AsyncClient, api: FakeApi) -> None:
    await register(client)
    token = csrf_of((await client.get(PAGE)).text)
    await client.post("/cart/add", data={"csrf_token": token, "injector_id": "1"})
    cart = (await client.get("/cart")).text
    assert "Подтвердить почту" in cart
    assert "Оформить заказ</button>" not in cart
    assert "Не подтверждена" in (await client.get("/profile")).text

    done = await client.post(PAGE, data={"csrf_token": token, "code": " 12 34 ", "next": "/cart"})
    assert (done.status_code, done.headers["location"]) == (303, "/cart")
    assert "Оформить заказ</button>" in (await client.get("/cart")).text
    # Подтвердившему страница больше не нужна.
    assert (await client.get(f"{PAGE}?next=/profile")).headers["location"] == "/profile"


@pytest.mark.parametrize("code", ["", "12", "12345", "abcd"])
async def test_malformed_code_does_not_spend_attempts(
    client: httpx.AsyncClient, api: FakeApi, code: str
) -> None:
    await register(client)
    token = csrf_of((await client.get(PAGE)).text)
    response = await client.post(PAGE, data={"csrf_token": token, "code": code})
    assert response.status_code == 422
    assert "Введите 4 цифры" in response.text
    assert not api.called("POST", "/auth/email/verify")


async def test_wrong_code_and_limits_are_explained(client: httpx.AsyncClient, api: FakeApi) -> None:
    await register(client)
    token = csrf_of((await client.get(PAGE)).text)
    wrong = await client.post(PAGE, data={"csrf_token": token, "code": "0000"})
    assert "Осталось попыток: 4" in wrong.text
    api.code_error = (429, "Слишком много")
    limited = await client.post(f"{PAGE}/resend", data={"csrf_token": token})
    assert limited.status_code == 429
    assert "Новый код можно запросить" in limited.text


async def test_address_can_be_fixed(client: httpx.AsyncClient) -> None:
    await register(client)
    token = csrf_of((await client.get(PAGE)).text)
    taken = {"csrf_token": token, "email": "buyer@example.com"}
    assert "уже существует" in (await client.post(f"{PAGE}/change", data=taken)).text
    fixed = {"csrf_token": token, "email": "right@example.com", "next": "/cart"}
    response = await client.post(f"{PAGE}/change", data=fixed)
    assert response.headers["location"] == f"{PAGE}?next=%2Fcart"
    assert "right@example.com" in (await client.get(PAGE)).text


async def test_checkout_with_outdated_session_leads_to_the_code(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    await login(client)
    token = csrf_of((await client.get("/profile")).text)
    await client.post("/cart/add", data={"csrf_token": token, "injector_id": "1"})
    api.unverified.add("buyer@example.com")
    response = await client.post("/checkout", data={"csrf_token": token})
    assert response.headers["location"] == f"{PAGE}?next=%2Fcart"


async def test_foreign_address_is_not_followed(client: httpx.AsyncClient) -> None:
    await login(client)
    assert (await client.get(f"{PAGE}?next=//evil.example")).headers["location"] == "/"


async def test_no_code_when_switched_off(client: httpx.AsyncClient, api: FakeApi) -> None:
    api.email_confirmation = False
    assert (await register(client)).headers["location"] == "/"


async def test_guest_is_sent_to_login(client: httpx.AsyncClient) -> None:
    assert (await client.get(PAGE)).headers["location"].startswith("/login")
