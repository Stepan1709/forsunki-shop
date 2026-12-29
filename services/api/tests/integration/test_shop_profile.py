"""Данные сайта (название, контакты, реквизиты) и услуги ремонта: права, проверки, порядок, кеш, письма."""

import importlib.util
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

PROFILE = {
    "shop_name": "Дизель-Сервис",
    "shop_phone": "+7 900 123-45-67",
    "shop_email": "info@example.com",
    "shop_address": "г. Казань, ул. Заводская, 5",
    "shop_hours": "Пн-Пт, 10:00-18:00",
    "owner_name": "ИП Иванов Иван Иванович",
    "owner_tax_id": "ИНН 123456789012",
}


async def save(client: httpx.AsyncClient, headers: dict[str, str], **patch: Any) -> httpx.Response:
    return await client.put("/admin/settings/shop", json={**PROFILE, **patch}, headers=headers)


# ------------------------------------------------------------------------------------ данные сайта
async def test_defaults_match_the_old_settings(client: httpx.AsyncClient) -> None:
    body = (await client.get("/settings/shop")).json()
    assert body["shop_name"] == "Forsunki"
    assert body["shop_phone"] == "+7 000 000-00-00"
    assert body["shop_hours"] == "Пн-Сб, 9:00-19:00"
    assert body["owner_name"] == ""
    assert body["owner_tax_id"] == ""


async def test_admin_saves_and_everyone_reads_the_new_values(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    response = await save(client, admin_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["updated_by_email"] == "admin@example.com"
    assert body["updated_at"]
    public = (await client.get("/settings/shop")).json()
    assert {k: public[k] for k in PROFILE} == PROFILE
    admin_view = (await client.get("/admin/settings/shop", headers=admin_headers)).json()
    assert admin_view["shop_name"] == "Дизель-Сервис"
    assert admin_view["updated_by_email"] == "admin@example.com"


async def test_public_profile_is_cached_but_reset_on_change(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    await save(client, admin_headers)
    assert (await client.get("/settings/shop")).json()["shop_name"] == "Дизель-Сервис"
    async with app.state.resources.engine.begin() as conn:  # правка в обход API: кеш её не видит
        await conn.execute(text("UPDATE site_texts SET value = 'Тихо' WHERE key = 'shop_name'"))
    assert (await client.get("/settings/shop")).json()["shop_name"] == "Дизель-Сервис"
    await save(client, admin_headers, shop_name="Громко")
    assert (await client.get("/settings/shop")).json()["shop_name"] == "Громко"


async def test_optional_fields_can_be_cleared(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    await save(client, admin_headers)
    cleared = await save(client, admin_headers, shop_address="", owner_name="", owner_tax_id="")
    assert cleared.status_code == 200
    body = (await client.get("/settings/shop")).json()
    assert body["shop_address"] == ""
    assert body["owner_name"] == ""


# ------------------------------------------------------------------------------------ тексты главной
async def test_home_texts_have_defaults_about_all_fuel_equipment(client: httpx.AsyncClient) -> None:
    body = (await client.get("/settings/shop")).json()
    assert body["home_title"].startswith("Продажа и ремонт: дизельные форсунки, ТНВД")
    assert body["home_cta_title"] == "Не работает что-то из топливной аппаратуры?"
    assert body["footer_tagline"]
    assert body["seo_description"]


async def test_admin_changes_home_texts_without_touching_shop_data(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    await save(client, admin_headers)
    response = await client.put(
        "/admin/settings/home",
        json={"home_title": "  Новый заголовок  ", "home_cta_button": "Позвонить"},
        headers=admin_headers,
    )
    assert response.status_code == 200
    public = (await client.get("/settings/shop")).json()
    assert public["home_title"] == "Новый заголовок"  # пробелы по краям убраны
    assert public["home_cta_button"] == "Позвонить"
    assert public["shop_name"] == "Дизель-Сервис"  # данные сайта не затронуты
    # Не указанные поля вернулись к значениям по умолчанию.
    assert public["home_cta_title"] == "Не работает что-то из топливной аппаратуры?"


async def test_shop_data_save_does_not_reset_home_texts(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    await client.put("/admin/settings/home", json={"home_title": "Свой"}, headers=admin_headers)
    await save(client, admin_headers)
    assert (await client.get("/settings/shop")).json()["home_title"] == "Свой"


async def test_cleared_home_text_falls_back_to_default(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    await client.put("/admin/settings/home", json={"home_title": "Свой"}, headers=admin_headers)
    await client.put("/admin/settings/home", json={"home_title": ""}, headers=admin_headers)
    title = (await client.get("/settings/shop")).json()["home_title"]
    assert title.startswith("Продажа и ремонт: дизельные форсунки")


async def test_home_text_too_long_is_rejected(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    response = await client.put(
        "/admin/settings/home", json={"home_cta_button": "я" * 41}, headers=admin_headers
    )
    assert response.status_code == 422


async def test_home_texts_are_admin_only(
    client: httpx.AsyncClient,
    master_headers: dict[str, str],
    customer_headers: dict[str, str],
) -> None:
    for headers in (master_headers, customer_headers):
        response = await client.put("/admin/settings/home", json={}, headers=headers)
        assert response.status_code == 403
    assert (await client.put("/admin/settings/home", json={})).status_code == 401


@pytest.mark.parametrize(
    "patch",
    [
        {"shop_name": ""},
        {"shop_name": "   "},
        {"shop_name": "я" * 41},
        {"shop_email": "not-an-email"},
        {"shop_phone": "1" * 33},
        {"shop_address": "а" * 201},
        {"owner_tax_id": "1" * 31},
    ],
)
async def test_invalid_profile_is_rejected_and_nothing_changes(
    client: httpx.AsyncClient, admin_headers: dict[str, str], patch: dict[str, str]
) -> None:
    assert (await save(client, admin_headers, **patch)).status_code == 422
    assert (await client.get("/settings/shop")).json()["shop_name"] == "Forsunki"


async def test_values_are_trimmed(client: httpx.AsyncClient, admin_headers: dict[str, str]) -> None:
    await save(client, admin_headers, shop_name="  Дизель  ", shop_phone=" +7 900 000-00-00 ")
    body = (await client.get("/settings/shop")).json()
    assert body["shop_name"] == "Дизель"
    assert body["shop_phone"] == "+7 900 000-00-00"


async def test_only_admin_can_change_or_read_admin_profile(
    client: httpx.AsyncClient,
    master_headers: dict[str, str],
    customer_headers: dict[str, str],
) -> None:
    for headers in (master_headers, customer_headers):
        assert (await save(client, headers)).status_code == 403
        assert (await client.get("/admin/settings/shop", headers=headers)).status_code == 403
    assert (await client.put("/admin/settings/shop", json=PROFILE)).status_code == 401
    assert (await client.get("/settings/shop")).json()["shop_name"] == "Forsunki"


async def test_shop_route_is_not_taken_for_a_switch_key(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    # Переключатели по-прежнему работают, а /admin/settings/shop это данные сайта.
    switched = await client.put(
        "/admin/settings/online_payment_enabled", json={"value": True}, headers=admin_headers
    )
    assert switched.status_code == 200
    assert (await client.get("/admin/settings", headers=admin_headers)).status_code == 200


# ------------------------------------------------------------------------------------ услуги
async def add(
    client: httpx.AsyncClient, headers: dict[str, str], title: str, price: str = "от 100 ₽"
) -> dict[str, Any]:
    response = await client.post(
        "/admin/repair-services", json={"title": title, "price": price}, headers=headers
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def titles(client: httpx.AsyncClient) -> list[str]:
    return [s["title"] for s in (await client.get("/repair-services")).json()]


async def test_services_start_empty_in_tests_and_are_public(client: httpx.AsyncClient) -> None:
    response = await client.get("/repair-services")
    assert response.status_code == 200
    assert response.json() == []


async def test_services_crud_and_order(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    a = await add(client, admin_headers, "Диагностика", "от 1 500 ₽")
    b = await add(client, admin_headers, "Ремонт ТНВД", "по договорённости")
    c = await add(client, admin_headers, "Чистка")
    assert [a["position"], b["position"], c["position"]] == [1, 2, 3]
    assert await titles(client) == ["Диагностика", "Ремонт ТНВД", "Чистка"]
    listed = (await client.get("/repair-services")).json()
    assert listed[1]["price"] == "по договорённости"

    patched = await client.patch(
        f"/admin/repair-services/{b['id']}", json={"price": "от 8 000 ₽"}, headers=admin_headers
    )
    assert patched.status_code == 200
    assert patched.json()["title"] == "Ремонт ТНВД"  # не переданное поле не менялось
    assert (await client.get("/repair-services")).json()[1]["price"] == "от 8 000 ₽"

    deleted = await client.delete(f"/admin/repair-services/{a['id']}", headers=admin_headers)
    assert deleted.status_code == 204
    assert await titles(client) == ["Ремонт ТНВД", "Чистка"]


async def test_move_swaps_neighbours_and_edges_are_noops(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    a = await add(client, admin_headers, "Первая")
    b = await add(client, admin_headers, "Вторая")
    c = await add(client, admin_headers, "Третья")

    async def move(item: dict[str, Any], direction: str) -> int:
        return (
            await client.post(
                f"/admin/repair-services/{item['id']}/move",
                params={"direction": direction},
                headers=admin_headers,
            )
        ).status_code

    assert await move(c, "up") == 204
    assert await titles(client) == ["Первая", "Третья", "Вторая"]
    assert await move(a, "up") == 204  # край списка: ничего не меняется
    assert await move(b, "down") == 204
    assert await titles(client) == ["Первая", "Третья", "Вторая"]
    assert await move(a, "down") == 204
    assert await titles(client) == ["Третья", "Первая", "Вторая"]
    added = await add(client, admin_headers, "Четвёртая")
    assert added["position"] > b["position"]
    assert (await titles(client))[-1] == "Четвёртая"


@pytest.mark.parametrize(
    "body",
    [
        {"title": "", "price": "от 1 ₽"},
        {"title": "А", "price": "от 1 ₽"},
        {"title": "Ремонт", "price": ""},
    ],
)
async def test_invalid_service_is_rejected(
    client: httpx.AsyncClient, admin_headers: dict[str, str], body: dict[str, str]
) -> None:
    response = await client.post("/admin/repair-services", json=body, headers=admin_headers)
    assert response.status_code == 422
    assert await titles(client) == []


async def test_unknown_service_gives_404(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    url = "/admin/repair-services/99999"
    assert (await client.patch(url, json={"price": "x"}, headers=admin_headers)).status_code == 404
    assert (await client.delete(url, headers=admin_headers)).status_code == 404
    moved = await client.post(f"{url}/move", params={"direction": "up"}, headers=admin_headers)
    assert moved.status_code == 404


async def test_services_admin_is_closed_to_others(
    client: httpx.AsyncClient,
    master_headers: dict[str, str],
    customer_headers: dict[str, str],
    admin_headers: dict[str, str],
) -> None:
    item = await add(client, admin_headers, "Диагностика")
    for headers in (master_headers, customer_headers):
        assert (await client.get("/admin/repair-services", headers=headers)).status_code == 403
        post = await client.post(
            "/admin/repair-services", json={"title": "Взлом", "price": "0"}, headers=headers
        )
        assert post.status_code == 403
        assert (
            await client.delete(f"/admin/repair-services/{item['id']}", headers=headers)
        ).status_code == 403
    assert (await client.get("/admin/repair-services")).status_code == 401
    assert await titles(client) == ["Диагностика"]


async def test_public_services_list_is_cached_and_reset_on_change(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    item = await add(client, admin_headers, "Диагностика")
    assert await titles(client) == ["Диагностика"]
    async with app.state.resources.engine.begin() as conn:  # правка в обход API
        await conn.execute(text("UPDATE repair_services SET title = 'Тихо'"))
    assert await titles(client) == ["Диагностика"]
    await client.patch(
        f"/admin/repair-services/{item['id']}", json={"price": "новая"}, headers=admin_headers
    )
    assert await titles(client) == ["Тихо"]


def test_migration_seeds_the_eight_existing_services() -> None:
    """Миграция переносит прежнюю таблицу цен из кода сайта (тесты таблицу очищают, поэтому смотрим на данные миграции)."""
    path = (
        Path(__file__).resolve().parents[2]
        / "migrations"
        / "versions"
        / "0027_site_profile_services.py"
    )
    spec = importlib.util.spec_from_file_location("m0027", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert len(module.SERVICES) == 8
    assert module.SERVICES[0] == ("Диагностика форсунок на стенде", "от 1 500 ₽")
    assert all(price.startswith("от ") for _, price in module.SERVICES)


async def test_every_change_updates_the_date(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    dates = []
    for name in ("Первое", "Второе"):
        body = {"shop_name": name, "shop_phone": "", "shop_email": ""}
        saved = await client.put("/admin/settings/shop", json=body, headers=admin_headers)
        dates.append(saved.json()["updated_at"])
    assert dates[0] < dates[1]
