"""Аналоги на сайте: кнопка в плитке, блок на карточке, «Посмотреть оригинал», правка в админке."""

import re
from typing import Any

import httpx
import pytest

from tests.conftest import csrf_of
from tests.fake_api import INJECTORS, FakeApi


def related(item_id: int, title: str, *, analog: bool, count: int = 1) -> dict[str, Any]:
    return {
        **INJECTORS[1],
        "id": item_id,
        "title": title,
        "oem_number": f"OEM-{item_id}",
        "is_analog": analog,
        "analogs_count": count,
        "analogs": [],
    }


def with_analogs(
    monkeypatch: pytest.MonkeyPatch, item_id: int, *, is_analog: bool, links: list[dict[str, Any]]
) -> None:
    monkeypatch.setitem(
        INJECTORS,
        item_id,
        {
            **INJECTORS[item_id],
            "is_analog": is_analog,
            "analogs_count": len(links),
            "analogs": links,
        },
    )


# ------------------------------------------------------------------------------------ плитка
async def test_tile_shows_analogs_button_only_when_there_are_analogs(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = (await client.get("/shop")).text
    assert "#analogs" not in page  # у товаров из тестовых данных аналогов нет
    monkeypatch.setitem(INJECTORS, 1, {**INJECTORS[1], "analogs_count": 3})
    page = (await client.get("/shop")).text
    assert 'href="/shop/bosch-0445110183-1#analogs"' in page
    assert "Аналоги (3)" in page


async def test_tile_of_analog_is_marked_and_button_mentions_original(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(INJECTORS, 1, {**INJECTORS[1], "is_analog": True, "analogs_count": 1})
    page = (await client.get("/shop")).text
    assert ">Аналог</span>" in page
    assert "Оригинал и аналоги (1)" in page


async def test_tile_still_links_to_the_card(client: httpx.AsyncClient) -> None:
    page = (await client.get("/shop")).text
    assert 'href="/shop/bosch-0445110183-1"' in page  # растянутая ссылка плитки на карточку


# ------------------------------------------------------------------------------------ карточка
async def test_original_card_lists_analogs_with_same_tiles(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    links = [
        related(21, "Китайская копия А", analog=True),
        related(22, "Китайская копия Б", analog=True),
    ]
    with_analogs(monkeypatch, 1, is_analog=False, links=links)
    page = (await client.get("/shop/bosch-0445110183-1")).text
    assert 'id="analogs"' in page
    assert ">Аналоги</h2>" in page
    assert "Китайская копия А" in page
    assert '-21"' in page  # плитки как в магазине
    assert "Посмотреть оригинал" not in page  # у оригинала такой кнопки нет
    assert 'id="originals"' not in page


async def test_analog_card_has_view_original_button_pointing_to_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    links = [related(30, "Оригинал Bosch", analog=False), related(31, "Другая копия", analog=True)]
    with_analogs(monkeypatch, 1, is_analog=True, links=links)
    page = (await client.get("/shop/bosch-0445110183-1")).text
    assert ">Аналог</span>" in page
    assert re.search(r'href="/shop/[^"]+-30" class="btn-secondary mt-4">Посмотреть оригинал', page)
    assert ">Оригинал</h2>" in page
    assert ">Другие аналоги</h2>" in page
    assert page.index("Оригинал Bosch") < page.index("Другая копия")  # сначала оригинал


async def test_view_original_scrolls_to_block_when_there_are_several(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    links = [related(40, "Оригинал 1", analog=False), related(41, "Оригинал 2", analog=False)]
    with_analogs(monkeypatch, 1, is_analog=True, links=links)
    page = (await client.get("/shop/bosch-0445110183-1")).text
    assert 'href="#originals"' in page
    assert 'id="originals"' in page
    assert ">Оригиналы</h2>" in page


async def test_analog_without_known_original_has_no_button(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_analogs(monkeypatch, 1, is_analog=True, links=[related(50, "Другая копия", analog=True)])
    page = (await client.get("/shop/bosch-0445110183-1")).text
    assert "Посмотреть оригинал" not in page  # оригинал не задан, кнопка вела бы в никуда


async def test_card_without_links_has_no_analog_block(client: httpx.AsyncClient) -> None:
    page = (await client.get("/shop/bosch-0445110183-1")).text
    assert 'id="analogs"' not in page


# ------------------------------------------------------------------------------------ админка
LINKS = [
    {
        "id": 7,
        "oem_number": "Z-777",
        "title": "Копия Z",
        "manufacturer": {"id": 1, "name": "Bosch", "slug": "bosch"},
        "is_analog": True,
        "is_active": False,
    }
]


async def test_edit_form_has_analog_flag_and_linked_products(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    api.analog_links = LINKS
    page = (await admin.get("/admin/products/1")).text
    assert 'name="is_analog"' in page
    assert "Копия Z" in page
    assert "аналог · скрыт" in page
    assert 'action="/admin/products/1/analogs/7/remove"' in page
    assert api.called("GET", "/admin/catalog/injectors/1/analogs")


async def test_new_product_form_has_flag_but_no_analog_section(admin: httpx.AsyncClient) -> None:
    page = (await admin.get("/admin/products/new")).text
    assert 'name="is_analog"' in page
    assert 'id="analogs"' not in page  # связать можно только готовый товар


async def test_search_offers_only_same_class_candidates_not_yet_linked(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    api.analog_links = LINKS
    other_class = {
        **INJECTORS[1],
        "id": 60,
        "title": "Из другого класса",
        "product_class": {"id": 2, "name": "ТНВД", "slug": "tnvd"},
    }
    same_class = {**INJECTORS[1], "id": 61, "title": "Кандидат того же класса"}
    linked = {**INJECTORS[1], "id": 7, "title": "Копия Z"}
    api.overrides["/admin/catalog/injectors"] = lambda call: httpx.Response(
        200,
        json={"items": [INJECTORS[1], other_class, same_class, linked], "next_cursor": None},
    )
    page = (await admin.get("/admin/products/1?analog_q=Z-77")).text
    assert "Кандидат того же класса" in page
    assert 'action="/admin/products/1/analogs/61"' in page
    assert "Из другого класса" not in page
    assert 'action="/admin/products/1/analogs/60"' not in page
    assert 'action="/admin/products/1/analogs/1"' not in page  # сам товар не предлагается
    assert 'action="/admin/products/1/analogs/7"' not in page  # уже связанный не предлагается
    assert api.called("GET", "/admin/catalog/injectors")[-1].params["q"] == "Z-77"


async def test_short_search_does_not_call_api(admin: httpx.AsyncClient, api: FakeApi) -> None:
    page = (await admin.get("/admin/products/1?analog_q=ab")).text
    assert "не менее 3 символов" in page
    assert not [c for c in api.calls if c.path == "/admin/catalog/injectors" and "q" in c.params]


async def test_add_and_remove_call_api(admin: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await admin.get("/admin/products/1")).text)
    added = await admin.post("/admin/products/1/analogs/61", data={"csrf_token": token})
    assert added.status_code == 303
    assert added.headers["location"] == "/admin/products/1#analogs"
    assert api.called("POST", "/admin/catalog/injectors/1/analogs/61")
    await admin.post("/admin/products/1/analogs/61/remove", data={"csrf_token": token})
    assert api.called("DELETE", "/admin/catalog/injectors/1/analogs/61")
    assert "Связь убрана." in (await admin.get("/admin/products/1")).text


async def test_api_refusals_are_shown_as_messages(admin: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await admin.get("/admin/products/1")).text)
    await admin.post("/admin/products/1/analogs/1", data={"csrf_token": token})
    assert "самого себя" in (await admin.get("/admin/products/1")).text
    await admin.post("/admin/products/1/analogs/9999", data={"csrf_token": token})
    assert "того же класса" in (await admin.get("/admin/products/1")).text


async def test_flag_is_sent_when_saving_the_product(admin: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await admin.get("/admin/products/1")).text)
    form = {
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
    await admin.post("/admin/products/1", data={**form, "is_analog": "1"})
    assert api.called("PATCH", "/admin/catalog/injectors/1")[-1].json["is_analog"] is True
    await admin.post("/admin/products/1", data=form)
    assert api.called("PATCH", "/admin/catalog/injectors/1")[-1].json["is_analog"] is False


async def test_analog_actions_require_admin(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await buyer.get("/profile")).text)
    for suffix in ("analogs/61", "analogs/61/remove"):
        response = await buyer.post(f"/admin/products/1/{suffix}", data={"csrf_token": token})
        assert response.status_code == 403
    assert not [c for c in api.calls if "/analogs" in c.path]
