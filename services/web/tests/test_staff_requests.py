"""Контакты в профиле, их подстановка в заявки и новая заявка в админке."""

import re

import httpx
import pytest

from tests.conftest import csrf_of
from tests.fake_api import REQUEST_NEW, FakeApi

NEW = "/admin/repair/requests/new"
ANNA = {
    "id": "a1",
    "name": "Анна <b>",
    "phone": "+7 921 000-11-22",
    "email": "anna@example.com",
    "has_account": True,
    "vehicles": ["BMW X5 (N57)"],
}
IVAN = {**ANNA, "id": "c2", "name": "Иван", "email": None, "vehicles": ["MAN TGX", "Vito"]}
REPAIR = {
    "kind": "repair",
    "name": "Иван",
    "phone": "89210001122",
    "vehicle": "MAN TGX",
    "description": "Течёт",
}


def value(page: str, name: str) -> str:
    found = re.search(rf'<input id="{name}"[^>]* value="([^"]*)"', page)
    assert found, name
    return found.group(1)


# ------------------------------------------------------------------------------------ профиль
async def test_contacts_are_saved_and_cleared(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await buyer.get("/profile")).text)
    data = {"csrf_token": token, "name": " Анна ", "phone": "+7 921 000-11-22"}
    response = await buyer.post("/profile/contacts", data=data)
    assert response.headers["location"] == "/profile#contacts"
    page = (await buyer.get("/profile")).text
    assert "Контакты сохранены." in page
    assert (value(page, "contact-name"), value(page, "contact-phone")) == (
        "Анна",
        "+7 921 000-11-22",
    )
    await buyer.post("/profile/contacts", data={"csrf_token": token})
    assert api.profile == {"name": None, "phone": None}


async def test_bad_phone_is_explained(buyer: httpx.AsyncClient) -> None:
    token = csrf_of((await buyer.get("/profile")).text)
    await buyer.post("/profile/contacts", data={"csrf_token": token, "phone": "плохой"})
    assert "Телефон: цифры, пробелы" in (await buyer.get("/profile")).text


@pytest.mark.parametrize("path", ["/repair", "/request-part"])
async def test_profile_fills_the_request(buyer: httpx.AsyncClient, api: FakeApi, path: str) -> None:
    api.profile = {"name": "Анна", "phone": "89210001122"}
    page = (await buyer.get(path)).text
    assert value(page, "name") == "Анна"
    assert value(page, "phone") == "89210001122"
    assert value(page, "email") == "buyer@example.com"


@pytest.mark.parametrize("path", ["/repair", "/request-part"])
async def test_guest_gets_an_empty_form(client: httpx.AsyncClient, api: FakeApi, path: str) -> None:
    api.profile = {"name": "Анна", "phone": "89210001122"}
    page = (await client.get(path)).text
    assert (value(page, "name"), value(page, "phone"), value(page, "email")) == ("", "", "")
    assert api.called("GET", "/users/me") == []


# ------------------------------------------------------------------------------------ новая заявка
async def test_staff_only(client: httpx.AsyncClient) -> None:
    assert (await client.get(NEW)).headers["location"].startswith("/login")


async def test_customer_is_denied(buyer: httpx.AsyncClient) -> None:
    assert (await buyer.get(NEW)).status_code == 403


async def test_master_sees_the_button_and_the_form(master: httpx.AsyncClient) -> None:
    page = (await master.get("/admin/repair/requests")).text
    assert f'href="{NEW}"' in page
    assert "/admin/repair/clients/new" not in page  # клиентов мастер не добавляет
    assert (await master.get(NEW)).status_code == 200


async def test_only_match_is_filled_in(admin: httpx.AsyncClient, api: FakeApi) -> None:
    api.contacts = [ANNA]
    page = (await admin.get(NEW, params={"q": "9210001122"})).text
    assert value(page, "name") == "Анна &lt;b&gt;"
    assert value(page, "phone") == ANNA["phone"]
    assert value(page, "email") == ANNA["email"]
    assert value(page, "vehicle") == "BMW X5 (N57)"


async def test_several_matches_are_offered(admin: httpx.AsyncClient, api: FakeApi) -> None:
    api.contacts = [ANNA, IVAN]
    page = (await admin.get(NEW, params={"q": "921"})).text
    assert value(page, "name") == ""  # кто из двоих звонит, решает сотрудник
    assert "pick=c2" in page
    page = (await admin.get(NEW, params={"q": "921", "pick": "c2"})).text
    assert value(page, "name") == "Иван"
    assert value(page, "vehicle") == ""
    assert "MAN TGX" in page  # машин две: кнопками


@pytest.mark.parametrize(
    ("q", "field"), [("89210001122", "phone"), ("new@example.com", "email"), ("Олег", "name")]
)
async def test_unknown_person_keeps_what_was_typed(
    admin: httpx.AsyncClient, q: str, field: str
) -> None:
    page = (await admin.get(NEW, params={"q": q})).text
    assert "Такого человека ещё не было" in page
    assert value(page, field) == q


async def test_short_query_is_explained(admin: httpx.AsyncClient) -> None:
    assert "не менее 3 символов" in (await admin.get(NEW, params={"q": "1"})).text


async def test_repair_request_is_created(master: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await master.get(NEW)).text)
    response = await master.post(NEW, data={**REPAIR, "csrf_token": token})
    assert response.headers["location"] == (
        f"/admin/repair/requests?kind=repair#request-{REQUEST_NEW}"
    )
    [call] = api.called("POST", "/admin/repair/requests/repair")
    assert call.json == {
        "name": "Иван",
        "phone": "89210001122",
        "email": None,
        "vehicle": "MAN TGX",
        "injector": None,
        "description": "Течёт",
    }
    assert call.headers["idempotency-key"]


async def test_part_request_is_created(admin: httpx.AsyncClient, api: FakeApi) -> None:
    page = (await admin.get(NEW, params={"kind": "part"})).text
    assert 'id="quantity"' in page
    data = {
        "csrf_token": csrf_of(page),
        "kind": "part",
        "name": "Иван",
        "email": "ivan@example.com",
        "part_article": "0445110183",
        "quantity": "4",
        "description": "Срочно",
    }
    await admin.post(NEW, data=data)
    [call] = api.called("POST", "/admin/repair/requests/part")
    assert (call.json["quantity"], call.json["comment"]) == (4, "Срочно")
    assert "description" not in call.json
    assert "Клиенту отправлено письмо." in (await admin.get("/admin/repair/requests")).text


@pytest.mark.parametrize(
    ("kind", "messages"),
    [
        ("repair", ["Укажите имя", "Укажите телефон или почту", "Опишите, что случилось"]),
        ("part", ["Укажите артикул, производителя", "Укажите количество"]),
    ],
)
async def test_mistakes_keep_what_was_typed(
    admin: httpx.AsyncClient, api: FakeApi, kind: str, messages: list[str]
) -> None:
    token = csrf_of((await admin.get(NEW)).text)
    data = {"csrf_token": token, "kind": kind, "vehicle": "MAN <TGX>"}
    response = await admin.post(NEW, data=data)
    assert response.status_code == 422
    for message in messages:
        assert message in response.text
    assert value(response.text, "vehicle") == "MAN &lt;TGX&gt;"
    assert not [c for c in api.calls if c.method == "POST" and "/requests/" in c.path]


async def test_post_requires_csrf(admin: httpx.AsyncClient, api: FakeApi) -> None:
    assert (await admin.post(NEW, data=REPAIR)).status_code == 403
    assert api.called("POST", "/admin/repair/requests/repair") == []
