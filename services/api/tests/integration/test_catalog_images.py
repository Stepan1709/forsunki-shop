"""Несколько изображений у форсунки: загрузка, порядок, главное, удаление, лимит, кэш и права."""

import asyncio
import uuid
from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy import text

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 64


def unique(data: bytes) -> bytes:
    """Файл с неповторимым содержимым: так объекты в S3 различимы между собой."""
    return data + uuid.uuid4().bytes


async def add_image(
    client: httpx.AsyncClient,
    injector_id: int,
    data: bytes = PNG,
    content_type: str = "image/png",
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.post(
        f"/catalog/injectors/{injector_id}/images",
        files={"file": ("photo", unique(data), content_type)},
        headers=headers,
    )


def without_query(url: str) -> str:
    """Ссылка без подписи: подпись зависит от времени, а путь к объекту нет."""
    return url.split("?")[0]


async def positions(app: FastAPI, injector_id: int) -> list[int]:
    async with app.state.resources.engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT position FROM injector_images WHERE injector_id = :i ORDER BY position, id"
            ),
            {"i": injector_id},
        )
        return [r[0] for r in rows]


# ------------------------------------------------------------------------------------ загрузка
async def test_first_upload_becomes_main_and_list_shows_it(
    client: httpx.AsyncClient, catalog: dict[str, int], admin_headers: dict[str, str]
) -> None:
    injector_id = catalog["bosch_new"]
    response = await add_image(client, injector_id, PNG, "image/png", admin_headers)

    assert response.status_code == 201, response.text
    card = response.json()
    assert len(card["images"]) == 1
    assert without_query(card["image_url"]) == without_query(card["images"][0]["url"])

    # Ссылка рабочая: по ней действительно отдаётся загруженный файл.
    async with httpx.AsyncClient() as plain:
        downloaded = await plain.get(card["image_url"])
    assert downloaded.status_code == 200
    assert downloaded.content.startswith(PNG)

    listed = {i["id"]: i for i in (await client.get("/catalog/injectors")).json()["items"]}
    assert without_query(listed[injector_id]["image_url"]) == without_query(card["image_url"])


async def test_several_images_keep_upload_order(
    app: FastAPI,
    client: httpx.AsyncClient,
    catalog: dict[str, int],
    admin_headers: dict[str, str],
) -> None:
    injector_id = catalog["bosch_new"]
    first = (await add_image(client, injector_id, PNG, "image/png", admin_headers)).json()
    second = (await add_image(client, injector_id, JPEG, "image/jpeg", admin_headers)).json()
    third = (await add_image(client, injector_id, WEBP, "image/webp", admin_headers)).json()

    assert [len(c["images"]) for c in (first, second, third)] == [1, 2, 3]
    public = (await client.get(f"/catalog/injectors/{injector_id}")).json()
    assert [i["id"] for i in public["images"]] == [i["id"] for i in third["images"]]
    # Главное по-прежнему первое загруженное.
    assert without_query(public["image_url"]) == without_query(public["images"][0]["url"])
    assert await positions(app, injector_id) == [0, 1, 2]


async def test_card_without_images_has_empty_list_and_no_url(
    client: httpx.AsyncClient, catalog: dict[str, int]
) -> None:
    card = (await client.get(f"/catalog/injectors/{catalog['bosch_new']}")).json()
    assert card["images"] == []
    assert card["image_url"] is None


async def test_upload_to_hidden_injector_works_and_returns_card(
    client: httpx.AsyncClient, catalog: dict[str, int], admin_headers: dict[str, str]
) -> None:
    # Раньше ответ строился по публичной карточке и для скрытого товара был 404, хотя файл уже сохранялся.
    response = await add_image(client, catalog["hidden"], PNG, "image/png", admin_headers)
    assert response.status_code == 201, response.text
    assert response.json()["is_active"] is False
    assert len(response.json()["images"]) == 1


async def test_upload_limit_is_enforced(
    client: httpx.AsyncClient, catalog: dict[str, int], admin_headers: dict[str, str]
) -> None:
    injector_id = catalog["bosch_new"]
    for _ in range(5):
        assert (
            await add_image(client, injector_id, PNG, "image/png", admin_headers)
        ).status_code == 201

    sixth = await add_image(client, injector_id, PNG, "image/png", admin_headers)
    assert sixth.status_code == 409
    assert "лимит" in sixth.json()["detail"]
    assert "5" in sixth.json()["detail"]
    assert len((await client.get(f"/catalog/injectors/{injector_id}")).json()["images"]) == 5


async def test_parallel_uploads_cannot_exceed_the_limit(
    app: FastAPI,
    client: httpx.AsyncClient,
    catalog: dict[str, int],
    admin_headers: dict[str, str],
) -> None:
    injector_id = catalog["bosch_new"]
    results = await asyncio.gather(
        *(add_image(client, injector_id, PNG, "image/png", admin_headers) for _ in range(9))
    )
    statuses = sorted(r.status_code for r in results)
    assert statuses == [201] * 5 + [409] * 4
    assert await positions(app, injector_id) == [0, 1, 2, 3, 4]  # без дыр и повторов


async def test_upload_rejects_wrong_type_fake_content_and_big_files(
    client: httpx.AsyncClient, catalog: dict[str, int], admin_headers: dict[str, str]
) -> None:
    injector_id = catalog["bosch_new"]

    wrong_type = await add_image(client, injector_id, b"text", "text/plain", admin_headers)
    fake_png = await add_image(
        client, injector_id, b"<html>evil</html>", "image/png", admin_headers
    )
    too_big = await add_image(
        client, injector_id, PNG + b"\x00" * (2 * 1024 * 1024), "image/png", admin_headers
    )

    assert wrong_type.status_code == 415
    assert fake_png.status_code == 415  # Content-Type заявлен png, а байты не png
    assert too_big.status_code == 413
    assert len((await client.get(f"/catalog/injectors/{injector_id}")).json()["images"]) == 0


async def test_upload_to_missing_injector_is_404(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    assert (await add_image(client, 999999, PNG, "image/png", admin_headers)).status_code == 404


# ------------------------------------------------------------------------------------ удаление
async def test_deleting_main_image_promotes_the_next_and_removes_the_object(
    app: FastAPI,
    client: httpx.AsyncClient,
    catalog: dict[str, int],
    admin_headers: dict[str, str],
) -> None:
    injector_id = catalog["bosch_new"]
    await add_image(client, injector_id, PNG, "image/png", admin_headers)
    await add_image(client, injector_id, JPEG, "image/jpeg", admin_headers)
    third = (await add_image(client, injector_id, WEBP, "image/webp", admin_headers)).json()
    main_id, next_id, last_id = (i["id"] for i in third["images"])
    main_url = third["images"][0]["url"]

    response = await client.delete(
        f"/catalog/injectors/{injector_id}/images/{main_id}", headers=admin_headers
    )

    assert response.status_code == 204
    card = (await client.get(f"/catalog/injectors/{injector_id}")).json()
    assert [i["id"] for i in card["images"]] == [next_id, last_id]
    assert without_query(card["image_url"]) == without_query(
        card["images"][0]["url"]
    )  # главным стало следующее
    assert await positions(app, injector_id) == [0, 1]  # позиции пересчитаны подряд
    async with httpx.AsyncClient() as plain:
        assert (await plain.get(main_url)).status_code == 404  # объект удалён из S3
        assert (await plain.get(card["images"][0]["url"])).status_code == 200


async def test_deleting_last_image_leaves_card_without_url(
    client: httpx.AsyncClient, catalog: dict[str, int], admin_headers: dict[str, str]
) -> None:
    injector_id = catalog["bosch_new"]
    only = (await add_image(client, injector_id, PNG, "image/png", admin_headers)).json()
    image_id = only["images"][0]["id"]
    assert (await client.get(f"/catalog/injectors/{injector_id}")).json()[
        "image_url"
    ]  # кэш прогрет

    await client.delete(
        f"/catalog/injectors/{injector_id}/images/{image_id}", headers=admin_headers
    )

    card = (await client.get(f"/catalog/injectors/{injector_id}")).json()
    assert card["image_url"] is None
    assert card["images"] == []


async def test_deleting_missing_or_foreign_image_is_safe(
    client: httpx.AsyncClient, catalog: dict[str, int], admin_headers: dict[str, str]
) -> None:
    mine, other = catalog["bosch_new"], catalog["denso_new"]
    image = (await add_image(client, mine, PNG, "image/png", admin_headers)).json()["images"][0][
        "id"
    ]

    # Несуществующее изображение и изображение другого товара: 204 и ничего не удалено.
    assert (
        await client.delete(f"/catalog/injectors/{mine}/images/999999", headers=admin_headers)
    ).status_code == 204
    assert (
        await client.delete(f"/catalog/injectors/{other}/images/{image}", headers=admin_headers)
    ).status_code == 204
    assert [i["id"] for i in (await client.get(f"/catalog/injectors/{mine}")).json()["images"]] == [
        image
    ]

    # Повтор настоящего удаления тоже безопасен.
    path = f"/catalog/injectors/{mine}/images/{image}"
    assert (await client.delete(path, headers=admin_headers)).status_code == 204
    assert (await client.delete(path, headers=admin_headers)).status_code == 204
    # Нет самого товара: 404.
    assert (
        await client.delete("/catalog/injectors/999999/images/1", headers=admin_headers)
    ).status_code == 404


async def test_deleting_image_works_for_hidden_item(
    client: httpx.AsyncClient, catalog: dict[str, int], admin_headers: dict[str, str]
) -> None:
    hidden = catalog["hidden"]
    image = (await add_image(client, hidden, PNG, "image/png", admin_headers)).json()["images"][0][
        "id"
    ]
    response = await client.delete(
        f"/catalog/injectors/{hidden}/images/{image}", headers=admin_headers
    )
    assert response.status_code == 204


# ------------------------------------------------------------------------------------ порядок
async def test_reorder_changes_main_image_and_card_order(
    app: FastAPI,
    client: httpx.AsyncClient,
    catalog: dict[str, int],
    admin_headers: dict[str, str],
) -> None:
    injector_id = catalog["bosch_new"]
    for data, ctype in ((PNG, "image/png"), (JPEG, "image/jpeg"), (WEBP, "image/webp")):
        await add_image(client, injector_id, data, ctype, admin_headers)
    a, b, c = await _ids(client, injector_id, admin_headers)
    assert (await client.get(f"/catalog/injectors/{injector_id}")).json()["images"]  # кэш прогрет

    response = await client.put(
        f"/catalog/injectors/{injector_id}/images/order",
        json={"image_ids": [c, a, b]},
        headers=admin_headers,
    )

    assert response.status_code == 200, response.text
    assert [i["id"] for i in response.json()["images"]] == [c, a, b]
    public = (await client.get(f"/catalog/injectors/{injector_id}")).json()
    assert [i["id"] for i in public["images"]] == [c, a, b]  # кэш сброшен
    assert without_query(public["image_url"]) == without_query(public["images"][0]["url"])
    listed = {i["id"]: i for i in (await client.get("/catalog/injectors")).json()["items"]}
    assert without_query(listed[injector_id]["image_url"]) == without_query(
        public["images"][0]["url"]
    )
    assert await positions(app, injector_id) == [0, 1, 2]


async def _ids(client: httpx.AsyncClient, injector_id: int, headers: dict[str, str]) -> list[int]:
    card = (await client.get(f"/admin/catalog/injectors/{injector_id}", headers=headers)).json()
    return [i["id"] for i in card["images"]]


async def test_reorder_rejects_anything_but_a_permutation(
    client: httpx.AsyncClient, catalog: dict[str, int], admin_headers: dict[str, str]
) -> None:
    mine, other = catalog["bosch_new"], catalog["denso_new"]
    await add_image(client, mine, PNG, "image/png", admin_headers)
    await add_image(client, mine, JPEG, "image/jpeg", admin_headers)
    foreign = (await add_image(client, other, PNG, "image/png", admin_headers)).json()["images"][0][
        "id"
    ]
    a, b = await _ids(client, mine, admin_headers)
    url = f"/catalog/injectors/{mine}/images/order"

    for bad in ([a], [a, b, 999], [a, a], [a, foreign], []):
        response = await client.put(url, json={"image_ids": bad}, headers=admin_headers)
        assert response.status_code == 422, bad
    assert await _ids(client, mine, admin_headers) == [a, b]  # порядок не изменился
    missing = await client.put(
        "/catalog/injectors/999999/images/order", json={"image_ids": []}, headers=admin_headers
    )
    assert missing.status_code == 404


# ------------------------------------------------------------------------------------ права и кэш
async def test_image_endpoints_require_admin(
    client: httpx.AsyncClient, catalog: dict[str, int], customer_headers: dict[str, str]
) -> None:
    injector_id = catalog["bosch_new"]
    calls: list[tuple[str, str, dict[str, Any]]] = [
        (
            "POST",
            f"/catalog/injectors/{injector_id}/images",
            {"files": {"file": ("p", PNG, "image/png")}},
        ),
        ("DELETE", f"/catalog/injectors/{injector_id}/images/1", {}),
        ("PUT", f"/catalog/injectors/{injector_id}/images/order", {"json": {"image_ids": []}}),
    ]
    for method, url, kwargs in calls:
        assert (await client.request(method, url, **kwargs)).status_code == 401, (method, url)
        denied = await client.request(method, url, headers=customer_headers, **kwargs)
        assert denied.status_code == 403, (method, url)


async def test_old_single_image_endpoints_are_gone(
    client: httpx.AsyncClient, catalog: dict[str, int], admin_headers: dict[str, str]
) -> None:
    path = f"/catalog/injectors/{catalog['bosch_new']}/image"
    put = await client.put(path, files={"file": ("p", PNG, "image/png")}, headers=admin_headers)
    delete = await client.delete(path, headers=admin_headers)
    assert put.status_code in (404, 405)
    assert delete.status_code in (404, 405)


async def test_card_and_list_caches_are_reset_after_every_change(
    client: httpx.AsyncClient, catalog: dict[str, int], admin_headers: dict[str, str]
) -> None:
    injector_id = catalog["bosch_new"]
    url = f"/catalog/injectors/{injector_id}"

    async def main_url_in_list() -> str | None:
        items = {i["id"]: i for i in (await client.get("/catalog/injectors")).json()["items"]}
        return items[injector_id]["image_url"]  # type: ignore[no-any-return]

    assert (await client.get(url)).json()["image_url"] is None
    assert await main_url_in_list() is None  # и карточка, и список в кэше

    added = (await add_image(client, injector_id, PNG, "image/png", admin_headers)).json()
    assert (await client.get(url)).json()["image_url"] is not None
    assert await main_url_in_list() is not None

    await client.delete(f"{url}/images/{added['images'][0]['id']}", headers=admin_headers)
    assert (await client.get(url)).json()["image_url"] is None
    assert await main_url_in_list() is None


async def test_public_read_mode_returns_stable_unsigned_urls(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    """При публичном бакете ссылка это `<публичный адрес>/<бакет>/<ключ>` без подписи и одна и та же при каждом чтении."""
    storage = app.state.resources.storage
    storage._public_base_url = "https://storage.example.test"
    try:
        injector_id = catalog["bosch_new"]
        added = await add_image(client, injector_id, headers=admin_headers)
        assert added.status_code == 201
        first = (await client.get(f"/catalog/injectors/{injector_id}")).json()["image_url"]
        second = (await client.get(f"/catalog/injectors/{injector_id}")).json()["image_url"]
    finally:
        storage._public_base_url = None
    assert first == second
    assert first.startswith("https://storage.example.test/forsunki-images/")
    assert "?" not in first
