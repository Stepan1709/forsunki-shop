"""Политика обработки персональных данных, согласие и галочки в формах заявок и регистрации."""

import re
import uuid

import httpx
import pytest

from app.legal import CONSENT_REQUIRED
from tests.conftest import csrf_of, get_token
from tests.fake_api import FakeApi

HTMX = {"HX-Request": "true"}
CHECKBOX = re.compile(r'<input id="consent" name="consent" type="checkbox"[^>]*>')


def checkbox(page: str) -> str:
    found = CHECKBOX.search(page)
    assert found, "на странице нет галочки согласия"
    return found.group(0)


def repair_data(token: str, **extra: str) -> dict[str, str]:
    return {
        "csrf_token": token,
        "idem": str(uuid.uuid4()),
        "name": "Иван",
        "phone": "+7 900 000-00-00",
        "email": "",
        "vehicle": "Sprinter OM651",
        "injector": "",
        "description": "Двигатель троит на холодную",
        "website": "",
        **extra,
    }


def part_data(token: str, **extra: str) -> dict[str, str]:
    return {
        "csrf_token": token,
        "idem": str(uuid.uuid4()),
        "name": "Пётр",
        "phone": "+7 900 111-22-33",
        "email": "",
        "injector_id": "",
        "part_article": "0 445 110 183",
        "part_manufacturer": "Bosch",
        "part_name": "",
        "quantity": "3",
        "vehicle": "",
        "comment": "",
        "website": "",
        **extra,
    }


# ------------------------------------------------------------------------------------ страницы
@pytest.mark.parametrize(
    ("path", "edition"),
    [("/privacy", "29 декабря 2026 года"), ("/consent", "12 декабря 2026 года")],
)
async def test_legal_pages_are_public_and_dated(
    client: httpx.AsyncClient, path: str, edition: str
) -> None:
    response = await client.get(path)
    assert response.status_code == 200
    assert f"Редакция от {edition}" in response.text
    assert 'name="csrf_token"' not in response.text  # формы на этих страницах нет


async def test_policy_names_the_operator_from_site_data(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.shop.update(
        shop_name="Дизель-Сервис",
        shop_email="info@example.com",
        shop_address="г. Казань, ул. Заводская, 5",
        owner_name="ИП Иванов Иван Иванович",
        owner_tax_id="ИНН 123456789012",
    )
    for path in ("/privacy", "/consent"):
        page = (await client.get(path)).text
        assert "ИП Иванов Иван Иванович" in page, path
        assert "ИНН 123456789012" in page, path
        assert "г. Казань, ул. Заводская, 5" in page, path
        assert 'href="mailto:info@example.com"' in page, path


async def test_policy_without_requisites_falls_back_to_the_site_name(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.shop.update(owner_name="", owner_tax_id="", shop_email="")
    page = (await client.get("/privacy")).text
    assert "<strong>Forsunki</strong>" in page
    assert "mailto:" not in page  # пустой адрес почты не превращается в пустую ссылку


async def test_policy_describes_data_retention_and_cookie(client: httpx.AsyncClient) -> None:
    page = (await client.get("/privacy")).text
    for expected in (
        "cookie",
        "90 дней",
        "14 дней",
        "десяти рабочих дней",
        "152-ФЗ",
        "Yandex Cloud",
    ):
        assert expected in page, expected


async def test_policy_escapes_requisites(client: httpx.AsyncClient, api: FakeApi) -> None:
    api.shop["owner_name"] = "<script>x</script>"
    page = (await client.get("/privacy")).text
    assert "<script>x</script>" not in page
    assert "&lt;script&gt;x&lt;/script&gt;" in page


async def test_footer_links_to_both_documents(client: httpx.AsyncClient) -> None:
    footer = (await client.get("/shop")).text.split("<footer", 1)[1]
    assert 'href="/privacy"' in footer
    assert 'href="/consent"' in footer


# ------------------------------------------------------------------------------------ галочки в формах
@pytest.mark.parametrize("path", ["/repair", "/request-part", "/register"])
async def test_forms_have_an_unchecked_required_checkbox_with_links(
    client: httpx.AsyncClient, path: str
) -> None:
    page = (await client.get(path)).text
    box = checkbox(page)
    assert "required" in box
    assert "checked" not in box  # по умолчанию не отмечена
    assert 'href="/consent"' in page
    assert 'href="/privacy"' in page


# ------------------------------------------------------------------------------------ заявка на ремонт
async def test_repair_without_consent_is_not_sent(client: httpx.AsyncClient, api: FakeApi) -> None:
    token = await get_token(client)
    response = await client.post("/repair", data=repair_data(token))
    assert response.status_code == 422
    assert CONSENT_REQUIRED in response.text
    assert "Двигатель троит на холодную" in response.text  # введённое не потеряно
    assert not api.called("POST", "/repair-requests")


async def test_repair_with_consent_sends_it_to_api(client: httpx.AsyncClient, api: FakeApi) -> None:
    token = await get_token(client)
    response = await client.post("/repair", data=repair_data(token, consent="on"), headers=HTMX)
    assert "Заявка принята" in response.text
    assert api.called("POST", "/repair-requests")[-1].json["consent"] is True


async def test_repair_keeps_the_checkbox_when_another_field_fails(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    token = await get_token(client)
    response = await client.post(
        "/repair", data=repair_data(token, consent="on", phone="", email="")
    )
    assert response.status_code == 422
    assert "checked" in checkbox(response.text)


async def test_repair_htmx_error_keeps_the_form_and_shows_the_message(
    client: httpx.AsyncClient,
) -> None:
    token = await get_token(client)
    response = await client.post("/repair", data=repair_data(token), headers=HTMX)
    assert response.status_code == 200
    assert "<html" not in response.text
    assert CONSENT_REQUIRED in response.text


# ------------------------------------------------------------------------------------ заявка на товар
async def test_part_request_without_consent_is_not_sent(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await client.get("/request-part")).text)
    response = await client.post("/request-part", data=part_data(token))
    assert response.status_code == 422
    assert CONSENT_REQUIRED in response.text
    assert "0 445 110 183" in response.text
    assert not api.called("POST", "/part-requests")


async def test_part_request_with_consent_sends_it_to_api(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await client.get("/request-part")).text)
    response = await client.post("/request-part", data=part_data(token, consent="on"), headers=HTMX)
    assert "Заявка на товар принята" in response.text
    assert api.called("POST", "/part-requests")[-1].json["consent"] is True


async def test_part_request_keeps_the_checkbox_on_error(client: httpx.AsyncClient) -> None:
    token = csrf_of((await client.get("/request-part")).text)
    response = await client.post("/request-part", data=part_data(token, consent="on", quantity=""))
    assert response.status_code == 422
    assert "checked" in checkbox(response.text)


# ------------------------------------------------------------------------------------ регистрация
def register_data(token: str, **extra: str) -> dict[str, str]:
    return {
        "csrf_token": token,
        "email": "reg@example.com",
        "password": "pass-12345",
        "password2": "pass-12345",
        **extra,
    }


async def test_registration_without_consent_is_not_sent(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    token = await get_token(client)
    response = await client.post("/register", data=register_data(token))
    assert response.status_code == 400
    assert CONSENT_REQUIRED in response.text
    assert 'value="reg@example.com"' in response.text  # почта не потеряна
    assert not api.called("POST", "/auth/register")


async def test_registration_with_consent_sends_it_to_api(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    token = await get_token(client)
    response = await client.post("/register", data=register_data(token, consent="on"))
    assert response.status_code == 303
    assert api.called("POST", "/auth/register")[-1].json["consent"] is True


async def test_registration_keeps_the_checkbox_when_passwords_differ(
    client: httpx.AsyncClient,
) -> None:
    token = await get_token(client)
    response = await client.post(
        "/register", data=register_data(token, consent="on", password2="other")
    )
    assert response.status_code == 400
    assert "checked" in checkbox(response.text)


async def test_forged_consent_value_is_not_enough_without_csrf(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    response = await client.post(
        "/register",
        data={
            "email": "x@example.com",
            "password": "pass-12345",
            "password2": "pass-12345",
            "consent": "on",
        },
    )
    assert response.status_code == 403
    assert not api.called("POST", "/auth/register")
