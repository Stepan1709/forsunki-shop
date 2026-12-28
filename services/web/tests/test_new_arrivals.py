"""Блок «Новинки» в магазине, бейдж «Новинка» и отметка в админке."""

from typing import Any

import httpx
import pytest
from httpx import Response

from tests.conftest import csrf_of
from tests.fake_api import INJECTORS, FakeApi

HTMX = {"HX-Request": "true"}


def new_item(item_id: int = 7, title: str = "Новая форсунка Bosch") -> dict[str, Any]:
    return {**INJECTORS[1], "id": item_id, "title": title, "is_new": True, "is_active": True}


# ------------------------------------------------------------------------------------ блок на странице
async def test_new_block_is_shown_on_clean_shop_page(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.new_items = [new_item(7, "Новая форсунка Bosch")]
    page = (await client.get("/shop")).text
    assert "Новинки" in page
    assert page.index("Новая форсунка Bosch") < page.index('id="results"')  # блок над результатами
    assert api.called("GET", "/catalog/new")


async def test_new_block_is_hidden_when_nothing_is_marked(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    page = (await client.get("/shop")).text
    assert 'id="new-title"' not in page
    assert api.called("GET", "/catalog/new")


async def test_new_block_is_not_shown_with_search_filters_or_cursor(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.new_items = [new_item()]
    for query in (
        "?q=0445",
        "?manufacturer=bosch",
        "?type=common_rail",
        "?condition=new",
        "?actuator=piezo",
        "?cursor=c2",
    ):
        page = (await client.get("/shop" + query)).text
        assert 'id="new-title"' not in page, query
    assert not api.called("GET", "/catalog/new")  # лишнего запроса к api нет


OOB_EMPTY = '<div id="new-block" hx-swap-oob="true"></div>'


async def test_new_block_is_in_a_container_that_htmx_can_replace(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.new_items = [new_item(7, "Новая форсунка Bosch")]
    page = (await client.get("/shop")).text
    assert (
        page.index('id="new-block"')
        < page.index("Новая форсунка Bosch")
        < page.index('id="results"')
    )
    assert "hx-swap-oob" not in page  # при обычной загрузке контейнер просто часть страницы
    empty = (await client.get("/shop?q=0445")).text
    assert '<div id="new-block"></div>' in empty  # контейнер на месте, но пустой
    assert 'id="new-title"' not in empty
    assert 'id="all-title"' not in empty


async def test_htmx_filter_removes_the_new_block_without_reloading(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.new_items = [new_item()]
    for query in ("?q=0445", "?manufacturer=bosch", "?condition=new", "?type=common_rail"):
        response = await client.get("/shop" + query, headers=HTMX)
        assert OOB_EMPTY in response.text, query  # htmx заменит контейнер пустым
        assert 'id="new-title"' not in response.text, query
    assert not api.called("GET", "/catalog/new")  # при фильтре лишнего запроса к api нет


async def test_htmx_request_with_cleared_filters_brings_the_new_block_back(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.new_items = [new_item(7, "Новая форсунка Bosch")]
    response = await client.get("/shop", headers=HTMX)
    assert '<div id="new-block" hx-swap-oob="true">' in response.text
    assert "Новая форсунка Bosch" in response.text
    assert 'id="all-title"' in response.text
    assert api.called("GET", "/catalog/new")


async def test_htmx_clean_request_without_new_items_returns_an_empty_container(
    client: httpx.AsyncClient,
) -> None:
    response = await client.get("/shop", headers=HTMX)
    assert OOB_EMPTY in response.text
    assert 'id="new-title"' not in response.text


async def test_show_more_does_not_touch_the_new_block(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.new_items = [new_item()]
    response = await client.get("/shop?cursor=c2", headers=HTMX)
    assert "new-block" not in response.text
    assert "hx-swap-oob" not in response.text
    assert not api.called("GET", "/catalog/new")


async def test_htmx_response_still_contains_the_results(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.new_items = [new_item()]
    response = await client.get("/shop?manufacturer=bosch", headers=HTMX)
    assert "Форсунка Bosch" in response.text
    assert "<html" not in response.text  # только фрагменты


async def test_htmx_new_block_failure_does_not_break_the_filter_response(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.overrides["/catalog/new"] = lambda call: Response(500, json={"detail": "boom"})
    response = await client.get("/shop", headers=HTMX)
    assert response.status_code == 200
    assert OOB_EMPTY in response.text
    assert "Форсунка Bosch" in response.text


async def test_results_spacing_depends_on_the_new_block(client: httpx.AsyncClient) -> None:
    page = (await client.get("/shop")).text
    assert 'id="results" class="mt-6 [#new-block:not(:empty)+&]:mt-3"' in page


async def test_shop_still_opens_when_new_items_request_fails(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.overrides["/catalog/new"] = lambda call: Response(500, json={"detail": "boom"})
    page = await client.get("/shop")
    assert page.status_code == 200
    assert "Форсунка Bosch" in page.text  # основной список на месте
    assert 'id="new-title"' not in page.text


async def test_badge_is_shown_only_for_marked_items(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.new_items = [new_item()]
    page = (await client.get("/shop")).text
    assert page.count(">Новинка</span>") >= 1  # у карточки в блоке есть бейдж
    plain = (await client.get("/shop?manufacturer=bosch")).text
    assert ">Новинка</span>" not in plain  # у обычных товаров бейджа нет


async def test_card_page_shows_new_badge(client: httpx.AsyncClient, api: FakeApi) -> None:
    api.overrides["/catalog/injectors/1"] = lambda call: Response(200, json=new_item(1))
    assert ">Новинка</span>" in (await client.get("/shop/bosch-0445110183-1")).text
    api.overrides.clear()
    assert ">Новинка</span>" not in (await client.get("/shop/bosch-0445110183-1")).text


# ------------------------------------------------------------------------------------ админка
async def test_admin_form_has_new_checkbox_reflecting_current_state(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    page = (await admin.get("/admin/products/1")).text
    assert 'name="is_new"' in page
    assert 'name="is_new" value="1" checked' not in page  # у товара 1 отметки нет
    api.overrides["/admin/catalog/injectors/1"] = lambda call: Response(200, json=new_item(1))
    marked = (await admin.get("/admin/products/1")).text
    assert 'name="is_new" value="1" checked' in marked


async def test_admin_saves_new_mark_and_clears_it(admin: httpx.AsyncClient, api: FakeApi) -> None:
    page = (await admin.get("/admin/products/1")).text
    token = csrf_of(page)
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
        "is_active": "1",
    }
    await admin.post("/admin/products/1", data={**base, "is_new": "1"})
    assert api.called("PATCH", "/admin/catalog/injectors/1")[-1].json["is_new"] is True
    await admin.post("/admin/products/1", data=base)  # галочка снята: поле не приходит
    assert api.called("PATCH", "/admin/catalog/injectors/1")[-1].json["is_new"] is False


async def test_admin_create_sends_new_flag(admin: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await admin.get("/admin/products/new")).text)
    await admin.post(
        "/admin/products",
        data={
            "csrf_token": token,
            "oem_number": "0 445 120 077",
            "title": "Новый товар",
            "manufacturer_id": "1",
            "class_id": "1",
            "type_id": "1",
            "condition": "new",
            "price": "1000",
            "stock": "1",
            "is_new": "1",
        },
    )
    assert api.called("POST", "/admin/catalog/injectors")[-1].json["is_new"] is True


async def test_admin_list_shows_new_badge(admin: httpx.AsyncClient, api: FakeApi) -> None:
    api.overrides["/admin/catalog/injectors"] = lambda call: Response(
        200, json={"items": [new_item(1)], "next_cursor": None}
    )
    page = (await admin.get("/admin/products")).text
    assert ">Новинка</span>" in page


# ------------------------------------------------------------------------------------ разделение блоков
async def test_all_products_heading_separates_blocks_when_new_block_is_shown(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.new_items = [new_item(7, "Новая форсунка Bosch")]
    page = (await client.get("/shop")).text
    assert page.index('id="new-title"') < page.index('id="all-title"') < page.index('id="results"')
    assert "Все товары" in page


async def test_all_products_heading_is_absent_without_new_block(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    page = (await client.get("/shop")).text
    assert 'id="all-title"' not in page  # без новинок отдельный заголовок не нужен
    assert 'id="results"' in page


async def test_new_item_stays_in_main_list_with_badge(
    client: httpx.AsyncClient, api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.new_items = [new_item(7, "Новая форсунка Bosch")]
    monkeypatch.setitem(INJECTORS, 1, {**INJECTORS[1], "is_new": True})
    page = (await client.get("/shop")).text
    results = page[page.index('id="results"') :]
    assert "Новинка</span>" in results  # бейдж и в основном списке
