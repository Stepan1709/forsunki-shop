"""Типы техники: фильтр в магазине, выбор в форме товара и страница управления списком."""

import httpx
from httpx import Response

from tests.conftest import csrf_of
from tests.fake_api import INJECTORS, FakeApi

HTMX = {"HX-Request": "true"}


# ------------------------------------------------------------------------------------ фильтр в магазине
async def test_shop_shows_a_checkbox_per_category(client: httpx.AsyncClient) -> None:
    page = (await client.get("/shop")).text
    assert "Тип техники" in page
    assert 'name="vehicle" value="1"' in page
    assert 'name="vehicle" value="2"' in page
    assert "Легковые" in page
    assert "Грузовые" in page
    assert "change from:input[name=vehicle]" in page  # фильтр срабатывает без кнопки «Найти»


async def test_selected_categories_are_forwarded_to_api_and_stay_checked(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    page = (await client.get("/shop?vehicle=1&vehicle=2")).text
    assert api.called("GET", "/catalog/injectors")[-1].multi_params["vehicle"] == ["1", "2"]
    assert 'value="1" checked' in page
    assert 'value="2" checked' in page
    # Без выбора параметр в api не уходит.
    await client.get("/shop")
    assert "vehicle" not in api.called("GET", "/catalog/injectors")[-1].multi_params


async def test_garbage_and_repeated_values_are_cleaned(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    await client.get("/shop?vehicle=abc&vehicle=1&vehicle=1&vehicle=")
    assert api.called("GET", "/catalog/injectors")[-1].multi_params["vehicle"] == ["1"]


async def test_new_block_is_hidden_when_a_vehicle_filter_is_chosen(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.new_items = [{**INJECTORS[1], "id": 7, "is_new": True}]
    assert 'id="new-title"' in (await client.get("/shop")).text
    assert 'id="new-title"' not in (await client.get("/shop?vehicle=1")).text


async def test_load_more_link_keeps_all_selected_categories(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    items = [i for i in INJECTORS.values() if i["is_active"]][:1]
    api.overrides["/catalog/injectors"] = lambda call: Response(
        200, json={"items": items, "next_cursor": "c2"}
    )
    page = (await client.get("/shop?vehicle=1&vehicle=2", headers=HTMX)).text
    assert "vehicle=1&amp;vehicle=2" in page
    assert "cursor=c2" in page


async def test_shop_opens_without_filter_when_categories_request_fails(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.overrides["/catalog/vehicle-categories"] = lambda call: Response(500, json={"detail": "x"})
    page = await client.get("/shop")
    assert page.status_code == 200
    assert 'name="vehicle"' not in page.text
    assert "Форсунка Bosch" in page.text


async def test_card_page_shows_categories(client: httpx.AsyncClient) -> None:
    page = (await client.get("/shop/bosch-0445110183-1")).text  # у товара 1 тип техники «Легковые»
    assert ">Легковые</span>" in page


# ------------------------------------------------------------------------------------ форма товара
async def test_product_form_lists_categories_and_checks_current_ones(
    admin: httpx.AsyncClient,
) -> None:
    page = (await admin.get("/admin/products/1")).text
    assert "Типы техники (можно несколько)" in page
    assert 'name="vehicle" value="1" checked' in page  # у товара 1 «Легковые»
    assert 'name="vehicle" value="2" checked' not in page


async def test_saving_product_sends_chosen_category_ids(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await admin.get("/admin/products/1")).text)
    base = {
        "csrf_token": token,
        "oem_number": "0 445 110 183",
        "title": "Форсунка",
        "manufacturer_id": "1",
        "class_id": "1",
        "type_id": "1",
        "condition": "new",
        "price": "45000",
        "stock": "5",
    }
    await admin.post("/admin/products/1", data={**base, "vehicle": ["1", "2"]})
    assert api.called("PATCH", "/admin/catalog/injectors/1")[-1].json["vehicle_category_ids"] == [
        1,
        2,
    ]
    # Ничего не выбрано: пустой список (api уберёт все типы техники); мусорные значения отбрасываются.
    await admin.post("/admin/products/1", data=base)
    assert api.called("PATCH", "/admin/catalog/injectors/1")[-1].json["vehicle_category_ids"] == []
    await admin.post("/admin/products/1", data={**base, "vehicle": ["x", "2"]})
    assert api.called("PATCH", "/admin/catalog/injectors/1")[-1].json["vehicle_category_ids"] == [2]


# ------------------------------------------------------------------------------------ страница управления
async def test_categories_page_shows_list_with_counts_and_forms(admin: httpx.AsyncClient) -> None:
    page = (await admin.get("/admin/categories")).text
    assert "Типы техники" in page
    assert 'action="/admin/categories/1"' in page
    assert 'action="/admin/categories/1/move"' in page
    assert 'action="/admin/categories/2/delete"' in page
    assert "Форсунок: 2" in page  # счётчик из api
    assert 'action="/admin/categories"' in page  # форма добавления


async def test_guest_menu_has_no_categories_link(client: httpx.AsyncClient) -> None:
    page = (await client.get("/")).text
    assert 'href="/admin/categories"' not in page
    assert 'href="/admin/extensions"' not in page


async def test_admin_menu_links_to_extensions_hub_with_categories_inside(
    admin: httpx.AsyncClient,
) -> None:
    # Пункт меню «Расширение»; типы техники открываются кнопкой на его странице.
    assert 'href="/admin/extensions"' in (await admin.get("/")).text
    assert 'href="/admin/categories"' in (await admin.get("/admin/extensions")).text


async def test_admin_creates_renames_moves_and_deletes(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await admin.get("/admin/categories")).text)

    await admin.post("/admin/categories", data={"csrf_token": token, "name": "  Спецтехника "})
    assert api.called("POST", "/admin/catalog/vehicle-categories")[-1].json == {
        "name": "Спецтехника"
    }

    await admin.post("/admin/categories/1", data={"csrf_token": token, "name": "Легковые авто"})
    assert api.called("PATCH", "/admin/catalog/vehicle-categories/1")[-1].json == {
        "name": "Легковые авто"
    }

    await admin.post("/admin/categories/2/move", data={"csrf_token": token, "direction": "up"})
    assert api.called("POST", "/admin/catalog/vehicle-categories/2/move")[-1].params == {
        "direction": "up"
    }

    await admin.post("/admin/categories/2/delete", data={"csrf_token": token})
    assert api.called("DELETE", "/admin/catalog/vehicle-categories/2")
    assert "Тип техники удалён." in (await admin.get("/admin/categories")).text


async def test_short_names_and_bad_direction_do_not_reach_api(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await admin.get("/admin/categories")).text)
    await admin.post("/admin/categories", data={"csrf_token": token, "name": "а"})
    await admin.post("/admin/categories/1", data={"csrf_token": token, "name": " "})
    await admin.post("/admin/categories/1/move", data={"csrf_token": token, "direction": "left"})
    assert not [c for c in api.calls if "vehicle-categories" in c.path and c.method != "GET"]
    assert "Название не короче 2 символов." in (await admin.get("/admin/categories")).text


async def test_duplicate_and_missing_category_are_reported_as_messages(
    admin: httpx.AsyncClient,
) -> None:
    token = csrf_of((await admin.get("/admin/categories")).text)
    dup = await admin.post("/admin/categories", data={"csrf_token": token, "name": "Грузовые"})
    assert dup.status_code == 303
    assert "уже есть" in (await admin.get("/admin/categories")).text
    gone = await admin.post("/admin/categories/9999/delete", data={"csrf_token": token})
    assert gone.status_code == 303
    assert "Тип техники не найден" in (await admin.get("/admin/categories")).text


async def test_category_actions_require_csrf(admin: httpx.AsyncClient, api: FakeApi) -> None:
    for path, data in (
        ("/admin/categories", {"name": "Новый тип"}),
        ("/admin/categories/1", {"name": "Другое"}),
        ("/admin/categories/1/delete", {}),
        ("/admin/categories/1/move", {"direction": "up"}),
    ):
        assert (await admin.post(path, data=data)).status_code == 403, path
    assert not [c for c in api.calls if "vehicle-categories" in c.path and c.method != "GET"]


async def test_category_pages_are_closed_to_customers(buyer: httpx.AsyncClient) -> None:
    assert (await buyer.get("/admin/categories")).status_code == 403
    token = csrf_of((await buyer.get("/profile")).text)
    response = await buyer.post("/admin/categories", data={"csrf_token": token, "name": "Тип"})
    assert response.status_code == 403
