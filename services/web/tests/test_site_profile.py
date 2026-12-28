"""Данные сайта и услуги ремонта: подвал, страницы, форма в настройках, вкладка «Услуги», кеш, отказ api."""

import re

import httpx
from fastapi import FastAPI

from app.shop_profile import ShopInfo
from tests.conftest import csrf_of
from tests.fake_api import FakeApi

HEADER = re.compile(r"</header>")


def footer(page: str) -> str:
    return page.split("<footer", 1)[1]


# ------------------------------------------------------------------------------------ подвал и страницы
async def test_footer_and_pages_use_the_profile_from_api(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.shop.update(
        shop_name="Дизель-Сервис",
        shop_phone="+7 900 123-45-67",
        shop_email="info@example.com",
        shop_address="г. Казань, ул. Заводская, 5",
        shop_hours="Пн-Пт, 10:00-18:00",
        owner_name="ИП Иванов Иван Иванович",
        owner_tax_id="ИНН 123456789012",
    )
    page = (await client.get("/shop")).text
    assert (
        "<title>Форсунки для дизельных двигателей, купить новые и восстановленные: Дизель-Сервис</title>"
        in page
    )
    assert page.count("Дизель-Сервис") >= 3  # заголовок, шапка и подвал
    tail = footer(page)
    for text in ("+7 900 123-45-67", "info@example.com", "г. Казань", "Пн-Пт, 10:00-18:00"):
        assert text in tail
    assert "ИП Иванов Иван Иванович, ИНН 123456789012" in tail
    for path in ("/about", "/repair"):
        contacts = (await client.get(path)).text
        assert "г. Казань, ул. Заводская, 5" in contacts
        assert "+7 900 123-45-67" in contacts
    assert "Forsunki" not in page


async def test_empty_fields_are_not_shown(client: httpx.AsyncClient, api: FakeApi) -> None:
    api.shop.update(shop_phone="", shop_address="", shop_hours="", owner_name="", owner_tax_id="")
    tail = footer((await client.get("/shop")).text)
    assert "+7 000" not in tail
    assert "Примерная" not in tail
    assert "ИНН" not in tail
    assert "repair@forsunki.local" in tail  # непустое поле остаётся


async def test_owner_requisites_only_when_filled(
    client: httpx.AsyncClient, api: FakeApi, app: FastAPI
) -> None:
    assert "ИНН" not in footer((await client.get("/shop")).text)
    api.shop["owner_tax_id"] = "ОГРНИП 304500116000157"
    app.state.shop_profile.invalidate()
    # с одним реквизитом запятая не нужна
    assert "ОГРНИП 304500116000157" in footer((await client.get("/shop")).text)


async def test_name_is_escaped(client: httpx.AsyncClient, api: FakeApi) -> None:
    api.shop["shop_name"] = "<b>Хак</b>"
    page = (await client.get("/shop")).text
    assert "<b>Хак</b>" not in page
    assert "&lt;b&gt;Хак&lt;/b&gt;" in page


async def test_manifest_and_preview_use_the_name(client: httpx.AsyncClient, api: FakeApi) -> None:
    api.shop["shop_name"] = "Дизель-Сервис"
    manifest = (await client.get("/site.webmanifest")).json()
    assert manifest["name"] == "Дизель-Сервис"
    page = (await client.get("/")).text
    assert 'property="og:site_name" content="Дизель-Сервис"' in page
    product = (await client.get("/shop/bosch-0445110183-1")).text
    assert "Дизель-Сервис" in re.search(r'property="og:title" content="([^"]*)"', product).group(1)  # type: ignore[union-attr]


# ------------------------------------------------------------------------------------ кеш и отказ api
async def test_profile_is_cached_between_requests(client: httpx.AsyncClient, api: FakeApi) -> None:
    await client.get("/shop")
    await client.get("/about")
    await client.get("/repair")
    assert len(api.called("GET", "/settings/shop")) == 1  # один запрос в api на несколько страниц


async def test_static_and_health_do_not_call_the_api_for_profile(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    await client.get("/static/brand/logo-256.png")
    await client.get("/health/live")
    assert not api.called("GET", "/settings/shop")


async def test_cache_expires_and_refreshes(
    client: httpx.AsyncClient, api: FakeApi, app: FastAPI
) -> None:
    await client.get("/shop")
    api.shop["shop_name"] = "Новое имя"
    assert "Новое имя" not in (await client.get("/shop")).text  # ещё в кеше
    app.state.shop_profile.invalidate()
    assert "Новое имя" in (await client.get("/shop")).text


async def test_site_keeps_working_with_defaults_when_api_is_down(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    from httpx import Response

    api.overrides["/settings/shop"] = lambda call: Response(500, json={"detail": "boom"})
    page = (await client.get("/shop")).text
    assert "Forsunki" in page  # значения по умолчанию из настроек
    assert "+7 000 000-00-00" in footer(page)


async def test_last_known_value_survives_a_later_failure(
    client: httpx.AsyncClient,
    api: FakeApi,
    app: FastAPI,
) -> None:
    from httpx import Response

    api.shop["shop_name"] = "Дизель-Сервис"
    await client.get("/shop")
    app.state.shop_profile.invalidate()
    api.overrides["/settings/shop"] = lambda call: Response(500, json={"detail": "boom"})
    assert "Дизель-Сервис" in (await client.get("/shop")).text


async def test_shop_info_from_api_ignores_unknown_keys() -> None:
    info = ShopInfo.from_api(
        {"shop_name": "А", "shop_phone": "1", "extra": "x", "updated_at": None}
    )
    assert (info.shop_name, info.shop_phone, info.owner_name) == ("А", "1", "")


# ------------------------------------------------------------------------------------ форма в настройках
async def test_settings_page_shows_the_form_with_current_values(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    api.shop["shop_phone"] = "+7 111 111-11-11"
    page = (await admin.get("/admin/extensions/settings")).text
    assert 'action="/admin/extensions/settings/shop"' in page
    assert 'value="+7 111 111-11-11"' in page
    for name in (
        "shop_name",
        "shop_phone",
        "shop_email",
        "shop_address",
        "shop_hours",
        "owner_name",
        "owner_tax_id",
    ):
        assert f'name="{name}"' in page
    assert "Данные сайта" in page
    assert "Способы оплаты" in page  # переключатели на месте


async def test_saving_profile_goes_to_api_and_is_visible_at_once(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await admin.get("/admin/extensions/settings")).text)
    response = await admin.post(
        "/admin/extensions/settings/shop",
        data={
            "csrf_token": token,
            "shop_name": "Дизель-Сервис",
            "shop_phone": "+7 900 000-00-00",
            "shop_email": "a@b.ru",
            "shop_address": "",
            "shop_hours": "",
            "owner_name": "",
            "owner_tax_id": "",
        },
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/extensions/settings"
    sent = api.called("PUT", "/admin/settings/shop")[-1].json
    assert sent["shop_name"] == "Дизель-Сервис"
    assert "Данные сайта сохранены" in (await admin.get("/admin/extensions/settings")).text
    assert "Дизель-Сервис" in (await admin.get("/shop")).text  # кеш сброшен после сохранения


async def test_validation_error_keeps_the_input(admin: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await admin.get("/admin/extensions/settings")).text)
    response = await admin.post(
        "/admin/extensions/settings/shop",
        data={"csrf_token": token, "shop_name": "  ", "shop_phone": "+7 123"},
    )
    assert response.status_code == 422
    assert "Название обязательно" in response.text
    assert 'value="+7 123"' in response.text
    assert api.shop["shop_name"] == "Forsunki"


async def _forbidden_profile_save(other: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await other.get("/profile")).text)
    response = await other.post(
        "/admin/extensions/settings/shop", data={"csrf_token": token, "shop_name": "Взлом"}
    )
    assert response.status_code == 403
    assert not api.called("PUT", "/admin/settings/shop")


async def test_master_cannot_save_the_profile(master: httpx.AsyncClient, api: FakeApi) -> None:
    await _forbidden_profile_save(master, api)


async def test_customer_cannot_save_the_profile(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    await _forbidden_profile_save(buyer, api)


async def test_profile_form_needs_csrf(admin: httpx.AsyncClient, api: FakeApi) -> None:
    response = await admin.post("/admin/extensions/settings/shop", data={"shop_name": "Взлом"})
    assert response.status_code == 403
    assert api.shop["shop_name"] == "Forsunki"


# ------------------------------------------------------------------------------------ страница «Ремонт»
async def test_repair_page_shows_services_from_api(client: httpx.AsyncClient, api: FakeApi) -> None:
    api.services[1]["price"] = "по договорённости"
    page = (await client.get("/repair")).text
    assert "Диагностика форсунок на стенде" in page
    assert "от 1 500 ₽" in page
    assert "по договорённости" in page


async def test_repair_page_without_services_has_a_fallback(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.services.clear()
    page = (await client.get("/repair")).text
    assert "Цены уточняйте у мастера" in page


async def test_repair_page_survives_services_failure(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    from httpx import Response

    api.overrides["/repair-services"] = lambda call: Response(500, json={"detail": "boom"})
    response = await client.get("/repair")
    assert response.status_code == 200
    assert "Цены уточняйте у мастера" in response.text


async def test_service_text_is_escaped(client: httpx.AsyncClient, api: FakeApi) -> None:
    api.services[0]["title"] = "<script>x</script>"
    page = (await client.get("/repair")).text
    assert "<script>x</script>" not in page
    assert "&lt;script&gt;x&lt;/script&gt;" in page


# ------------------------------------------------------------------------------------ вкладка «Услуги»
async def test_admin_menu_has_services_tab_next_to_products(admin: httpx.AsyncClient) -> None:
    page = (await admin.get("/shop")).text
    assert 'href="/admin/services"' in page
    header = page.split("</header>")[0]
    assert header.index('href="/admin/products"') < header.index('href="/admin/services"')


async def test_services_tab_is_hidden_from_customers(buyer: httpx.AsyncClient) -> None:
    assert 'href="/admin/services"' not in (await buyer.get("/shop")).text


async def test_services_tab_is_hidden_from_masters(master: httpx.AsyncClient) -> None:
    assert 'href="/admin/services"' not in (await master.get("/shop")).text


async def test_services_page_lists_items_with_controls(admin: httpx.AsyncClient) -> None:
    page = (await admin.get("/admin/services")).text
    assert "Диагностика форсунок на стенде" in page
    assert 'action="/admin/services/1/move"' in page
    assert 'action="/admin/services/1/delete"' in page
    assert 'action="/admin/services"' in page  # форма добавления
    first_up = re.search(r'aria-label="Выше: Диагностика[^>]*>', page)
    assert first_up
    assert "disabled" in first_up.group(0)  # у первой строки «выше» недоступна


async def test_services_page_is_closed_to_masters(master: httpx.AsyncClient, api: FakeApi) -> None:
    assert (await master.get("/admin/services")).status_code == 403
    assert not api.called("GET", "/admin/repair-services")


async def test_services_page_is_closed_to_customers(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    assert (await buyer.get("/admin/services")).status_code == 403
    assert not api.called("GET", "/admin/repair-services")


async def test_services_page_redirects_guests_to_login(client: httpx.AsyncClient) -> None:
    assert (await client.get("/admin/services")).status_code == 303


async def test_add_update_delete_and_move(admin: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await admin.get("/admin/services")).text)

    added = await admin.post(
        "/admin/services", data={"csrf_token": token, "title": "  Проверка  ", "price": "от 900 ₽"}
    )
    assert added.status_code == 303
    assert api.called("POST", "/admin/repair-services")[-1].json == {
        "title": "Проверка",
        "price": "от 900 ₽",
    }
    assert "Услуга добавлена" in (await admin.get("/admin/services")).text

    await admin.post(
        "/admin/services/2",
        data={"csrf_token": token, "title": "Ремонт ТНВД", "price": "от 9 000 ₽"},
    )
    assert api.called("PATCH", "/admin/repair-services/2")[-1].json == {
        "title": "Ремонт ТНВД",
        "price": "от 9 000 ₽",
    }

    await admin.post("/admin/services/2/move", data={"csrf_token": token, "direction": "up"})
    assert api.called("POST", "/admin/repair-services/2/move")[-1].params["direction"] == "up"
    assert [s["id"] for s in api.services][:2] == [2, 1]

    await admin.post("/admin/services/1/delete", data={"csrf_token": token})
    assert all(s["id"] != 1 for s in api.services)


async def test_bad_direction_is_not_sent_and_errors_are_flashed(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await admin.get("/admin/services")).text)
    await admin.post("/admin/services/2/move", data={"csrf_token": token, "direction": "sideways"})
    assert not api.called("POST", "/admin/repair-services/2/move")
    await admin.post("/admin/services/999/delete", data={"csrf_token": token})
    assert "Услуга не найдена" in (await admin.get("/admin/services")).text
    await admin.post("/admin/services", data={"csrf_token": token, "title": "А", "price": "1"})
    assert "Ошибка валидации" in (await admin.get("/admin/services")).text


async def test_services_forms_need_csrf(admin: httpx.AsyncClient, api: FakeApi) -> None:
    for path, data in (
        ("/admin/services", {"title": "Взлом", "price": "0"}),
        ("/admin/services/1/delete", {}),
        ("/admin/services/1/move", {"direction": "down"}),
    ):
        assert (await admin.post(path, data=data)).status_code == 403
    assert len(api.services) == 2


# ------------------------------------------------------------------------------------ тексты главной страницы
async def test_home_page_uses_texts_about_all_fuel_equipment(client: httpx.AsyncClient) -> None:
    page = (await client.get("/")).text
    assert "Продажа и ремонт: дизельные форсунки, ТНВД и другая топливная аппаратура" in page
    assert "Не работает что-то из топливной аппаратуры?" in page
    assert "Форсунка не работает?" not in page
    assert "Продажа и ремонт дизельной топливной аппаратуры" in page  # строка в подвале
    assert "<title>Forsunki: дизельная топливная аппаратура</title>" in page


async def test_home_page_shows_edited_texts_and_escapes_them(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.shop["home_title"] = "Свой <b>заголовок</b>"
    api.shop["home_benefit2_title"] = "Своя карточка"
    page = (await client.get("/")).text
    assert "Свой &lt;b&gt;заголовок&lt;/b&gt;" in page
    assert "<b>заголовок</b>" not in page
    assert "Своя карточка" in page


async def test_settings_page_has_the_home_texts_form(admin: httpx.AsyncClient) -> None:
    page = (await admin.get("/admin/extensions/settings")).text
    assert 'action="/admin/extensions/settings/home"' in page
    for name in (
        "home_title",
        "home_subtitle",
        "home_cta_title",
        "home_cta_button",
        "footer_tagline",
        "seo_title",
        "seo_description",
    ):
        assert f'name="{name}"' in page
    assert "Не работает что-то из топливной аппаратуры?" in page  # текущее значение в поле


async def test_saving_home_texts_goes_to_api_and_is_visible_at_once(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await admin.get("/admin/extensions/settings")).text)
    response = await admin.post(
        "/admin/extensions/settings/home",
        data={"csrf_token": token, "home_title": "Ремонт и продажа", "home_cta_title": ""},
    )
    assert response.status_code == 303
    sent = api.called("PUT", "/admin/settings/home")[-1].json
    assert sent["home_title"] == "Ремонт и продажа"
    assert "csrf_token" not in sent
    assert (
        "Тексты главной страницы сохранены" in (await admin.get("/admin/extensions/settings")).text
    )
    page = (await admin.get("/")).text
    assert "Ремонт и продажа" in page  # кеш сброшен после сохранения
    assert "Не работает что-то из топливной аппаратуры?" in page  # пустое поле = по умолчанию


async def _forbidden_home_save(other: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await other.get("/profile")).text)
    response = await other.post(
        "/admin/extensions/settings/home", data={"csrf_token": token, "home_title": "Взлом"}
    )
    assert response.status_code == 403
    assert not api.called("PUT", "/admin/settings/home")


async def test_master_cannot_save_home_texts(master: httpx.AsyncClient, api: FakeApi) -> None:
    await _forbidden_home_save(master, api)


async def test_customer_cannot_save_home_texts(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    await _forbidden_home_save(buyer, api)
