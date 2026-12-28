"""Несколько изображений товара: управление в админке и галерея на странице товара."""

from typing import Any

import httpx
from httpx import Response

from tests.conftest import csrf_of
from tests.fake_api import INJECTORS, FakeApi

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100
BIG = b"\x89PNG\r\n\x1a\n" + b"0" * (2 * 1024 * 1024 + 10)


def card_with_images(count: int, base: dict[str, Any] | None = None) -> dict[str, Any]:
    images = [{"id": 100 + n, "url": f"http://s3.test/{n}.jpg?sig=a&x=1"} for n in range(count)]
    return {
        **(base or INJECTORS[1]),
        "images": images,
        "image_url": images[0]["url"] if images else None,
    }


async def token(admin: httpx.AsyncClient, injector_id: int = 1) -> str:
    return csrf_of((await admin.get(f"/admin/products/{injector_id}")).text)


# ------------------------------------------------------------------------------------ форма в админке
async def test_admin_form_shows_grid_with_main_marker_and_controls(
    admin: httpx.AsyncClient,
) -> None:
    page = (await admin.get("/admin/products/2")).text  # у товара 2 два изображения
    assert "(2 из 5)" in page
    assert page.count("Главное</span>") == 1
    assert 'action="/admin/products/2/images/11/move"' in page
    assert 'action="/admin/products/2/images/12/delete"' in page
    # «Сделать главной» только у второго: первое и так главное.
    assert 'action="/admin/products/2/images/12/main"' in page
    assert 'action="/admin/products/2/images/11/main"' not in page
    assert 'name="files"' in page
    assert "multiple" in page


async def test_admin_form_without_images_offers_upload_only(admin: httpx.AsyncClient) -> None:
    page = (await admin.get("/admin/products/1")).text
    assert "(0 из 5)" in page
    assert "/images/" not in page.replace('/images"', "")  # управляющих форм нет
    assert 'name="files"' in page


async def test_upload_form_is_replaced_by_notice_at_the_limit(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    full = card_with_images(5)
    api.overrides["/admin/catalog/injectors/1"] = lambda call: Response(200, json=full)
    page = (await admin.get("/admin/products/1")).text
    assert "(5 из 5)" in page
    assert "Достигнут лимит изображений (5)" in page
    assert 'name="files"' not in page


# ------------------------------------------------------------------------------------ загрузка
async def test_upload_sends_each_file_to_api_and_reports_the_total(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    response = await admin.post(
        "/admin/products/1/images",
        data={"csrf_token": await token(admin)},
        files=[("files", ("a.png", PNG, "image/png")), ("files", ("b.png", PNG, "image/png"))],
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/products/1"
    assert len(api.called("POST", "/catalog/injectors/1/images")) == 2
    assert "Загружено изображений: 2." in (await admin.get("/admin/products/1")).text


async def test_upload_without_files_does_not_call_api(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    await admin.post(
        "/admin/products/1/images",
        data={"csrf_token": await token(admin)},
        files=[
            ("files", ("", b"", "application/octet-stream"))
        ],  # так браузер шлёт «ничего не выбрано»
    )
    assert not api.called("POST", "/catalog/injectors/1/images")
    assert "Выберите файлы" in (await admin.get("/admin/products/1")).text


async def test_oversized_file_is_skipped_but_others_are_uploaded(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    await admin.post(
        "/admin/products/1/images",
        data={"csrf_token": await token(admin)},
        files=[("files", ("big.png", BIG, "image/png")), ("files", ("ok.png", PNG, "image/png"))],
    )
    assert (
        len(api.called("POST", "/catalog/injectors/1/images")) == 1
    )  # большой файл до api не дошёл
    page = (await admin.get("/admin/products/1")).text
    assert "Загружено изображений: 1." in page
    assert "big.png: больше 2 МБ" in page


async def test_limit_reached_stops_the_upload_and_explains(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    api.image_limit_reached = True
    await admin.post(
        "/admin/products/1/images",
        data={"csrf_token": await token(admin)},
        files=[("files", ("a.png", PNG, "image/png")), ("files", ("b.png", PNG, "image/png"))],
    )
    assert (
        len(api.called("POST", "/catalog/injectors/1/images")) == 1
    )  # второй файл уже не отправляли
    assert "Достигнут лимит изображений: 5" in (await admin.get("/admin/products/1")).text


async def test_upload_to_missing_product_is_reported(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    csrf = await token(admin)
    await admin.post(
        "/admin/products/9999/images",
        data={"csrf_token": csrf},
        files=[("files", ("a.png", PNG, "image/png"))],
    )
    assert api.called("POST", "/catalog/injectors/9999/images")
    assert "Товар не найден" in (await admin.get("/admin/products/1")).text


# ------------------------------------------------------------------------------------ перетаскивание
async def test_form_has_dropzone_markup_for_the_script(admin: httpx.AsyncClient) -> None:
    page = (await admin.get("/admin/products/2")).text  # у товара 2 два изображения из пяти
    assert "data-image-drop" in page
    assert 'data-url="/admin/products/2/images"' in page
    assert 'data-max-bytes="2097152"' in page
    assert 'data-slots="3"' in page
    assert "data-dropzone" in page
    assert "data-upload-list" in page
    assert "/static/js/image_drop.js" in page
    # Запасной вариант без JavaScript остаётся: поле выбора и кнопка.
    assert 'name="files"' in page
    assert "data-fallback" in page


async def test_json_mode_reports_result_without_redirect_or_flash(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    response = await admin.post(
        "/admin/products/1/images",
        data={"csrf_token": await token(admin)},
        files=[("files", ("a.png", PNG, "image/png"))],
        headers={"Accept": "application/json"},
    )
    assert response.status_code == 200
    assert response.json() == {"chosen": 1, "uploaded": 1, "problems": []}
    assert len(api.called("POST", "/catalog/injectors/1/images")) == 1
    # Итог показывает сам скрипт: сообщений в сессии не остаётся.
    assert "Загружено изображений" not in (await admin.get("/admin/products/1")).text


async def test_json_mode_reports_oversized_file(admin: httpx.AsyncClient, api: FakeApi) -> None:
    response = await admin.post(
        "/admin/products/1/images",
        data={"csrf_token": await token(admin)},
        files=[("files", ("big.png", BIG, "image/png"))],
        headers={"Accept": "application/json"},
    )
    assert response.json() == {"chosen": 1, "uploaded": 0, "problems": ["big.png: больше 2 МБ"]}
    assert not api.called("POST", "/catalog/injectors/1/images")


async def test_json_mode_reports_the_limit(admin: httpx.AsyncClient, api: FakeApi) -> None:
    api.image_limit_reached = True
    response = await admin.post(
        "/admin/products/1/images",
        data={"csrf_token": await token(admin)},
        files=[("files", ("a.png", PNG, "image/png"))],
        headers={"Accept": "application/json"},
    )
    body = response.json()
    assert body["uploaded"] == 0
    assert "лимит" in body["problems"][0].lower()


async def test_json_mode_requires_csrf(admin: httpx.AsyncClient, api: FakeApi) -> None:
    response = await admin.post(
        "/admin/products/1/images",
        files=[("files", ("a.png", PNG, "image/png"))],
        headers={"Accept": "application/json"},
    )
    assert response.status_code == 403
    assert not api.called("POST", "/catalog/injectors/1/images")


# ------------------------------------------------------------------------------------ порядок и удаление
async def test_move_right_swaps_with_neighbour(admin: httpx.AsyncClient, api: FakeApi) -> None:
    response = await admin.post(
        "/admin/products/2/images/11/move",
        data={"csrf_token": await token(admin, 2), "direction": "right"},
    )
    assert response.status_code == 303
    assert api.called("PUT", "/catalog/injectors/2/images/order")[-1].json == {
        "image_ids": [12, 11]
    }


async def test_move_at_the_edge_changes_nothing(admin: httpx.AsyncClient, api: FakeApi) -> None:
    csrf = await token(admin, 2)
    await admin.post(
        "/admin/products/2/images/11/move", data={"csrf_token": csrf, "direction": "left"}
    )
    await admin.post(
        "/admin/products/2/images/12/move", data={"csrf_token": csrf, "direction": "right"}
    )
    assert not api.called("PUT", "/catalog/injectors/2/images/order")


async def test_make_main_moves_image_to_front_and_keeps_the_rest(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    api.overrides["/admin/catalog/injectors/1"] = lambda call: Response(
        200, json=card_with_images(4)
    )
    csrf = await token(admin)
    await admin.post("/admin/products/1/images/102/main", data={"csrf_token": csrf})
    assert api.called("PUT", "/catalog/injectors/1/images/order")[-1].json == {
        "image_ids": [102, 100, 101, 103]
    }
    # Уже главное: запрос не отправляется.
    await admin.post("/admin/products/1/images/100/main", data={"csrf_token": csrf})
    assert len(api.called("PUT", "/catalog/injectors/1/images/order")) == 1


async def test_move_and_main_report_unknown_image(admin: httpx.AsyncClient, api: FakeApi) -> None:
    csrf = await token(admin, 2)
    await admin.post(
        "/admin/products/2/images/777/move", data={"csrf_token": csrf, "direction": "left"}
    )
    await admin.post("/admin/products/2/images/777/main", data={"csrf_token": csrf})
    await admin.post(
        "/admin/products/2/images/11/move", data={"csrf_token": csrf, "direction": "up"}
    )
    assert not api.called("PUT", "/catalog/injectors/2/images/order")
    assert "Изображение не найдено" in (await admin.get("/admin/products/2")).text


async def test_order_conflict_from_api_is_shown_as_message(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    # Другая вкладка успела изменить список: api отвечает 422, сайт просит повторить.
    api.overrides["/catalog/injectors/2/images/order"] = lambda call: Response(
        422, json={"detail": "Укажите ровно те изображения"}
    )
    await admin.post(
        "/admin/products/2/images/11/move",
        data={"csrf_token": await token(admin, 2), "direction": "right"},
    )
    assert "Список изображений изменился" in (await admin.get("/admin/products/2")).text


async def test_delete_image_calls_api_and_flashes(admin: httpx.AsyncClient, api: FakeApi) -> None:
    response = await admin.post(
        "/admin/products/2/images/11/delete", data={"csrf_token": await token(admin, 2)}
    )
    assert response.status_code == 303
    assert api.called("DELETE", "/catalog/injectors/2/images/11")
    assert "Изображение удалено." in (await admin.get("/admin/products/2")).text


async def test_image_actions_require_csrf(admin: httpx.AsyncClient, api: FakeApi) -> None:
    for path, data in (
        ("/admin/products/2/images", {}),
        ("/admin/products/2/images/11/delete", {}),
        ("/admin/products/2/images/11/move", {"direction": "left"}),
        ("/admin/products/2/images/11/main", {}),
    ):
        assert (await admin.post(path, data=data)).status_code == 403, path
    assert not [c for c in api.calls if "/images" in c.path and c.method != "GET"]


async def test_image_actions_are_closed_to_customers(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    csrf = csrf_of((await buyer.get("/profile")).text)
    for path in (
        "/admin/products/2/images/11/delete",
        "/admin/products/2/images/11/main",
    ):
        assert (await buyer.post(path, data={"csrf_token": csrf})).status_code == 403
    assert not [c for c in api.calls if "/images" in c.path and c.method != "GET"]


# ------------------------------------------------------------------------------------ галерея
async def test_gallery_shows_main_image_and_thumbnails(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.overrides["/catalog/injectors/1"] = lambda call: Response(200, json=card_with_images(3))
    page = (await client.get("/shop/bosch-0445110183-1")).text
    assert (
        'src="http://s3.test/0.jpg?sig=a&amp;x=1"' in page
    )  # крупное главное (амперсанд экранирован)
    assert page.count('aria-label="Показать изображение') == 3  # три миниатюры
    assert "x-data=" in page
    assert ':src="current"' in page
    # Без JavaScript миниатюры остаются обычными ссылками на файл.
    assert 'href="http://s3.test/1.jpg?sig=a&amp;x=1"' in page


async def test_gallery_with_single_image_has_no_thumbnails(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.overrides["/catalog/injectors/1"] = lambda call: Response(200, json=card_with_images(1))
    page = (await client.get("/shop/bosch-0445110183-1")).text
    assert 'src="http://s3.test/0.jpg?sig=a&amp;x=1"' in page
    assert "Показать изображение" not in page


async def test_card_without_images_shows_placeholder(client: httpx.AsyncClient) -> None:
    page = (await client.get("/shop/bosch-0445110183-1")).text  # у товара 1 изображений нет
    assert "<svg" in page
    assert "x-data=" not in page.split("<h1", 1)[0].split('<div class="grid', 1)[-1]
    assert "Показать изображение" not in page


async def test_gallery_urls_cannot_break_out_of_attributes(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    evil = card_with_images(2)
    evil["images"][1]["url"] = 'http://s3.test/x.jpg" onmouseover="alert(1)'
    api.overrides["/catalog/injectors/1"] = lambda call: Response(200, json=evil)
    page = (await client.get("/shop/bosch-0445110183-1")).text
    assert 'onmouseover="alert(1)' not in page
    assert "&#34; onmouseover=&#34;alert(1)" in page or "\\u0022 onmouseover" in page
