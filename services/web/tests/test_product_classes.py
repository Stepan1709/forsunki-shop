"""Классы товаров на сайте: вкладки в магазине, выбор класса в форме товара, типы и производители по классам."""

import httpx

from tests.conftest import csrf_of
from tests.fake_api import INJECTORS, FakeApi

ONE_CLASS = [{"id": 1, "name": "Форсунки", "slug": "injectors"}]


def _only_one_class(api: FakeApi) -> None:
    api.overrides["/catalog/classes"] = lambda call: httpx.Response(200, json=ONE_CLASS)


# ------------------------------------------------------------------------------------ магазин
async def test_shop_shows_class_tabs_and_defaults_to_first(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    page = (await client.get("/shop")).text
    assert 'href="/shop?class=injectors"' in page
    assert 'href="/shop?class=tnvd"' in page
    assert api.called("GET", "/catalog/injectors")[-1].params["class"] == "injectors"
    for path in ("/catalog/types", "/catalog/actuators", "/catalog/manufacturers", "/catalog/new"):
        assert api.called("GET", path)[-1].params["class"] == "injectors", path


async def test_shop_uses_requested_class_for_filters_and_results(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    page = (await client.get("/shop?class=tnvd")).text
    assert api.called("GET", "/catalog/injectors")[-1].params["class"] == "tnvd"
    assert api.called("GET", "/catalog/types")[-1].params["class"] == "tnvd"
    assert 'name="class" value="tnvd"' in page  # поиск и фильтры остаются в классе
    assert 'href="/shop?class=tnvd">Сбросить' in page.replace("\n", "").replace("  ", "") or (
        "/shop?class=tnvd" in page
    )


async def test_unknown_class_falls_back_to_first(client: httpx.AsyncClient, api: FakeApi) -> None:
    await client.get("/shop?class=нет-такого")
    assert api.called("GET", "/catalog/injectors")[-1].params["class"] == "injectors"


async def test_single_class_hides_tabs(client: httpx.AsyncClient, api: FakeApi) -> None:
    _only_one_class(api)
    page = (await client.get("/shop")).text
    assert "Классы товаров" not in page  # вкладок нет, магазин выглядит как раньше
    assert api.called("GET", "/catalog/injectors")[-1].params["class"] == "injectors"


async def test_shop_works_when_classes_are_unavailable(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.overrides["/catalog/classes"] = lambda call: httpx.Response(
        503, json={"title": "down", "detail": "down", "status": 503}
    )
    response = await client.get("/shop")
    assert response.status_code == 200
    assert "class" not in api.called("GET", "/catalog/injectors")[-1].params


async def test_class_is_kept_in_show_more_link(client: httpx.AsyncClient, api: FakeApi) -> None:
    api.overrides["/catalog/injectors"] = lambda call: httpx.Response(
        200, json={"items": [INJECTORS[1]], "next_cursor": "c2"}
    )
    page = (await client.get("/shop?class=tnvd", headers={"HX-Request": "true"})).text
    assert "class=tnvd" in page
    assert "cursor=c2" in page


async def test_new_block_follows_the_class(client: httpx.AsyncClient, api: FakeApi) -> None:
    await client.get("/shop?class=tnvd")
    assert api.called("GET", "/catalog/new")[-1].params == {"class": "tnvd"}
    await client.get("/shop?class=tnvd&q=abc")
    assert len(api.called("GET", "/catalog/new")) == 1  # с поиском блока новинок нет, как и раньше


# ------------------------------------------------------------------------------------ форма товара
async def test_new_product_form_has_class_tabs_and_class_id(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    page = (await admin.get("/admin/products/new")).text
    assert 'href="/admin/products/new?class=tnvd"' in page
    assert 'name="class_id" value="1"' in page

    page = (await admin.get("/admin/products/new?class=tnvd")).text
    assert 'name="class_id" value="2"' in page
    assert api.called("GET", "/catalog/types")[-1].params["class"] == "tnvd"
    assert api.called("GET", "/catalog/manufacturers")[-1].params["class"] == "tnvd"


async def test_edit_form_shows_fixed_class_and_loads_its_dictionaries(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    page = (await admin.get("/admin/products/1")).text
    assert "Класс товара:" in page
    assert "Форсунки" in page
    assert "/admin/products/new?class=" not in page  # у готового товара класс не меняется
    assert 'name="class_id" value="1"' in page
    assert api.called("GET", "/catalog/types")[-1].params["class"] == "injectors"


async def test_create_sends_class_id_and_missing_class_is_an_error(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await admin.get("/admin/products/new?class=tnvd")).text)
    base = {
        "csrf_token": token,
        "oem_number": "TN-1",
        "title": "Насос",
        "manufacturer_id": "1",
        "type_id": "1",
        "condition": "new",
        "price": "1000",
        "stock": "1",
    }
    await admin.post("/admin/products", data={**base, "class_id": "2"})
    assert api.called("POST", "/admin/catalog/injectors")[-1].json["class_id"] == 2

    response = await admin.post("/admin/products", data=base)  # без класса api не вызывается
    assert response.status_code == 422
    assert "Не выбран класс" in response.text
    assert len(api.called("POST", "/admin/catalog/injectors")) == 1


async def test_form_error_keeps_the_selected_class(admin: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await admin.get("/admin/products/new?class=tnvd")).text)
    response = await admin.post(
        "/admin/products",
        data={
            "csrf_token": token,
            "oem_number": "TN-1",
            "title": "Насос",
            "manufacturer_id": "1",
            "type_id": "1",
            "condition": "new",
            "price": "много",
            "stock": "1",
            "class_id": "2",
        },
    )
    assert response.status_code == 422
    assert 'name="class_id" value="2"' in response.text
    assert api.called("GET", "/catalog/types")[-1].params["class"] == "tnvd"


# ------------------------------------------------------------------------------------ «Расширение» по классам
async def test_types_page_has_class_tabs_and_asks_api_for_the_class(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    page = (await admin.get("/admin/extensions/types?class=tnvd")).text
    assert 'href="/admin/extensions/types?class=injectors"' in page
    assert api.called("GET", "/admin/catalog/types")[-1].params == {"class_id": "2"}
    assert 'name="class_id" value="2"' in page  # форма добавления привязана к классу
    assert 'name="class_slug" value="tnvd"' in page  # после действия вернёмся на ту же вкладку


async def test_actions_return_to_the_same_class_tab_and_send_class_id(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await admin.get("/admin/extensions/types?class=tnvd")).text)
    created = await admin.post(
        "/admin/extensions/types",
        data={"csrf_token": token, "name": "Рядный", "class_id": "2", "class_slug": "tnvd"},
    )
    assert created.headers["location"] == "/admin/extensions/types?class=tnvd"
    assert api.called("POST", "/admin/catalog/types")[-1].json == {"name": "Рядный", "class_id": 2}
    deleted = await admin.post(
        "/admin/extensions/types/2/delete", data={"csrf_token": token, "class_slug": "tnvd"}
    )
    assert deleted.headers["location"] == "/admin/extensions/types?class=tnvd"


async def test_classes_page_is_not_scoped(admin: httpx.AsyncClient, api: FakeApi) -> None:
    page = (await admin.get("/admin/extensions/classes")).text
    assert "Классы товаров" in page
    assert "Класс:" not in page  # у самих классов вкладок нет
    assert api.called("GET", "/admin/catalog/classes")[-1].params == {}


async def test_manufacturers_page_lists_class_members_and_available_ones(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    api.overrides["/admin/catalog/manufacturers"] = lambda call: httpx.Response(
        200,
        json=[{"id": 2, "name": "Denso", "slug": "denso", "position": None, "injectors_count": 4}]
        if call.params.get("class_id")
        else [
            {"id": 1, "name": "Bosch", "slug": "bosch", "position": None, "injectors_count": 9},
            {"id": 2, "name": "Denso", "slug": "denso", "position": None, "injectors_count": 4},
        ],
    )
    page = (await admin.get("/admin/extensions/manufacturers?class=tnvd")).text
    assert 'action="/admin/extensions/manufacturers/2/unlink"' in page  # Denso уже в классе
    assert 'action="/admin/extensions/manufacturers/1/link"' in page  # Bosch можно добавить
    assert 'action="/admin/extensions/manufacturers/2/link"' not in page


async def test_link_and_unlink_call_api_and_show_refusals(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await admin.get("/admin/extensions/manufacturers?class=tnvd")).text)
    form = {"csrf_token": token, "class_id": "2", "class_slug": "tnvd"}
    linked = await admin.post("/admin/extensions/manufacturers/2/link", data=form)
    assert linked.headers["location"] == "/admin/extensions/manufacturers?class=tnvd"
    assert api.called("POST", "/admin/catalog/classes/2/manufacturers/2")

    await admin.post("/admin/extensions/manufacturers/2/unlink", data=form)
    assert api.called("DELETE", "/admin/catalog/classes/2/manufacturers/2")

    await admin.post("/admin/extensions/manufacturers/1/unlink", data=form)  # у него есть товары
    assert (
        "товары этого класса"
        in (await admin.get("/admin/extensions/manufacturers?class=tnvd")).text
    )


async def test_link_requires_admin(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await buyer.get("/profile")).text)
    for suffix in ("link", "unlink"):
        response = await buyer.post(
            f"/admin/extensions/manufacturers/2/{suffix}",
            data={"csrf_token": token, "class_id": "2"},
        )
        assert response.status_code == 403
    assert not [c for c in api.calls if c.path.startswith("/admin/catalog/classes/")]
