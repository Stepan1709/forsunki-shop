"""Раздел «Расширение»: главная с кнопками, производители, типы форсунок, приводы; фильтры и форма из справочников."""

import httpx
import pytest

from tests.conftest import csrf_of
from tests.fake_api import FakeApi

KEYS = ["classes", "manufacturers", "types", "actuators"]


async def _token(admin: httpx.AsyncClient) -> str:
    return csrf_of((await admin.get("/admin/extensions/types")).text)


# ------------------------------------------------------------------------------------ главная
async def test_hub_has_buttons_for_every_dictionary(admin: httpx.AsyncClient) -> None:
    page = (await admin.get("/admin/extensions")).text
    assert "Расширение" in page
    assert 'href="/admin/categories"' in page  # типы техники остались отдельной страницей
    for key in KEYS:
        assert f'href="/admin/extensions/{key}"' in page


async def test_menu_links_to_extensions_for_admin(admin: httpx.AsyncClient) -> None:
    page = (await admin.get("/profile")).text
    assert 'href="/admin/extensions"' in page
    assert ">Типы техники</a>" not in page  # пункт меню переименован в «Расширение»


async def test_vehicle_categories_page_links_back_to_hub(admin: httpx.AsyncClient) -> None:
    assert 'href="/admin/extensions"' in (await admin.get("/admin/categories")).text


# ------------------------------------------------------------------------------------ справочники
@pytest.mark.parametrize("key", KEYS)
async def test_dictionary_page_lists_values_with_counts(admin: httpx.AsyncClient, key: str) -> None:
    page = (await admin.get(f"/admin/extensions/{key}")).text
    assert "Товаров" in page
    assert f'action="/admin/extensions/{key}"' in page  # форма добавления
    assert f'action="/admin/extensions/{key}/1/delete"' in page


async def test_manufacturers_have_no_order_buttons_but_types_do(admin: httpx.AsyncClient) -> None:
    assert "/move" not in (await admin.get("/admin/extensions/manufacturers")).text
    assert "/admin/extensions/types/1/move" in (await admin.get("/admin/extensions/types")).text


@pytest.mark.parametrize("key", KEYS)
async def test_create_rename_delete_call_api(
    admin: httpx.AsyncClient, api: FakeApi, key: str
) -> None:
    token = await _token(admin)
    base = f"/admin/catalog/{key}"
    await admin.post(f"/admin/extensions/{key}", data={"csrf_token": token, "name": "  Новый  "})
    assert api.called("POST", base)[-1].json == {"name": "Новый"}
    await admin.post(f"/admin/extensions/{key}/2", data={"csrf_token": token, "name": "Другой"})
    assert api.called("PATCH", f"{base}/2")[-1].json == {"name": "Другой"}
    await admin.post(f"/admin/extensions/{key}/2/delete", data={"csrf_token": token})
    assert api.called("DELETE", f"{base}/2")
    assert "Название сохранено." in (await admin.get(f"/admin/extensions/{key}")).text


async def test_move_passes_direction_and_rejects_unknown(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    token = await _token(admin)
    await admin.post(
        "/admin/extensions/types/2/move", data={"csrf_token": token, "direction": "up"}
    )
    assert api.called("POST", "/admin/catalog/types/2/move")[-1].params == {"direction": "up"}
    await admin.post(
        "/admin/extensions/types/2/move", data={"csrf_token": token, "direction": "sideways"}
    )
    assert (
        len(api.called("POST", "/admin/catalog/types/2/move")) == 1
    )  # неверное направление не ушло


async def test_short_name_does_not_call_api(admin: httpx.AsyncClient, api: FakeApi) -> None:
    token = await _token(admin)
    await admin.post("/admin/extensions/types", data={"csrf_token": token, "name": " a "})
    assert not api.called("POST", "/admin/catalog/types")
    assert "не короче 2 символов" in (await admin.get("/admin/extensions/types")).text


async def test_api_refusals_are_shown_as_messages(admin: httpx.AsyncClient) -> None:
    token = await _token(admin)
    await admin.post("/admin/extensions/types", data={"csrf_token": token, "name": "Дубль"})
    assert "уже есть в списке" in (await admin.get("/admin/extensions/types")).text
    await admin.post("/admin/extensions/types/1/delete", data={"csrf_token": token})
    assert "используется у товаров" in (await admin.get("/admin/extensions/types")).text
    await admin.post("/admin/extensions/types/9999", data={"csrf_token": token, "name": "Имя"})
    assert "не найдено" in (await admin.get("/admin/extensions/types")).text


async def test_unknown_dictionary_is_404(admin: httpx.AsyncClient) -> None:
    assert (await admin.get("/admin/extensions/unknown")).status_code == 404


# ------------------------------------------------------------------------------------ права
async def test_extensions_require_admin(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await buyer.get("/profile")).text)
    assert (await buyer.get("/admin/extensions")).status_code == 403
    assert (await buyer.get("/admin/extensions/types")).status_code == 403
    for suffix in ("", "/1", "/1/delete", "/1/move"):
        response = await buyer.post(
            f"/admin/extensions/types{suffix}",
            data={"csrf_token": token, "name": "Взлом", "direction": "up"},
        )
        assert response.status_code == 403
    assert not [c for c in api.calls if c.path.startswith("/admin/catalog/types")]


async def test_master_cannot_open_extensions(master: httpx.AsyncClient) -> None:
    assert (await master.get("/admin/extensions")).status_code == 403


async def test_extension_actions_require_csrf(admin: httpx.AsyncClient) -> None:
    for suffix in ("", "/1", "/1/delete"):
        response = await admin.post(f"/admin/extensions/types{suffix}", data={"name": "Имя"})
        assert response.status_code == 403


# ------------------------------------------------------------------------------------ магазин и форма берут значения из справочников
async def test_shop_filters_are_built_from_dictionaries(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    page = (await client.get("/shop")).text
    assert '<option value="pump_injector"' in page
    assert ">Насос-форсунка</option>" in page
    assert '<option value="electromagnetic"' in page
    assert api.called("GET", "/catalog/types")
    assert api.called("GET", "/catalog/actuators")


async def test_product_form_selects_use_ids_and_names(admin: httpx.AsyncClient) -> None:
    page = (await admin.get("/admin/products/1")).text
    assert 'name="type_id"' in page
    assert '<option value="1" selected>Common Rail</option>' in page
    assert 'name="actuator_id"' in page
    assert '<option value="2" selected>Пьезо</option>' in page  # привод товара 1


async def test_card_shows_names_from_dictionary(client: httpx.AsyncClient) -> None:
    page = (await client.get("/shop/bosch-0445110183-1")).text
    assert "Common Rail" in page
    assert "Пьезо" in page
