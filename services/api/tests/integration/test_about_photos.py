"""Фото мастерской на странице «О нас»: загрузка, подпись, порядок, удаление, лимит и права."""

import asyncio
from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy import text

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
PUBLIC = "/content/about"
ADMIN = "/admin/content"
PHOTOS = f"{ADMIN}/photos"


async def upload(
    client: httpx.AsyncClient,
    headers: dict[str, str] | None,
    data: bytes = PNG,
    content_type: str = "image/png",
) -> httpx.Response:
    return await client.post(PHOTOS, files={"file": ("p", data, content_type)}, headers=headers)


async def public_photos(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    photos: list[dict[str, Any]] = (await client.get(PUBLIC)).json()["photos"]
    return photos


async def test_uploaded_photo_is_visible_at_once_and_file_opens(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    assert await public_photos(client) == []  # прогревает кэш пустым списком
    response = await upload(client, admin_headers)
    assert response.status_code == 201, response.text

    [photo] = await public_photos(client)
    assert photo["id"] == response.json()["id"]
    assert photo["caption"] == ""
    assert "key" not in photo
    async with httpx.AsyncClient() as plain:
        assert (await plain.get(photo["url"])).content == PNG


async def test_caption_order_and_delete(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    a, b, c = [(await upload(client, admin_headers)).json() for _ in range(3)]

    changed = await client.patch(
        f"{PHOTOS}/{b['id']}", json={"caption": " Стенд "}, headers=admin_headers
    )
    assert changed.json()["caption"] == "Стенд"
    move = f"{PHOTOS}/{c['id']}/move?direction=up"
    assert (await client.post(move, headers=admin_headers)).status_code == 204
    # Первое фото выше уже некуда: не ошибка.
    edge = f"{PHOTOS}/{a['id']}/move?direction=up"
    assert (await client.post(edge, headers=admin_headers)).status_code == 204
    photos = await public_photos(client)
    assert [p["id"] for p in photos] == [a["id"], c["id"], b["id"]]
    assert photos[2]["caption"] == "Стенд"

    url = photos[0]["url"]
    deleted = await client.delete(f"{PHOTOS}/{a['id']}", headers=admin_headers)
    assert deleted.status_code == 204
    assert [p["id"] for p in await public_photos(client)] == [c["id"], b["id"]]
    async with httpx.AsyncClient() as plain:
        assert (await plain.get(url)).status_code == 404  # файл удалён и из хранилища

    overview = (await client.get(ADMIN, headers=admin_headers)).json()
    assert len(overview["photos"]) == 2
    assert overview["photos_max"] == 12


async def test_parallel_uploads_do_not_exceed_limit(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    async with app.state.resources.engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO about_photos (image_key, position)"
                " SELECT 'about/seed-' || n, n FROM generate_series(1, 11) n"
            )
        )
    results = await asyncio.gather(*(upload(client, admin_headers) for _ in range(4)))
    assert sorted(r.status_code for r in results) == [201, 409, 409, 409]
    assert len(await public_photos(client)) == 12


async def test_wrong_files_are_rejected(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    assert (await upload(client, admin_headers, b"GIF89a", "image/gif")).status_code == 415
    assert (await upload(client, admin_headers, b"<svg/>", "image/png")).status_code == 415
    big = PNG + b"0" * (2 * 1024 * 1024)
    assert (await upload(client, admin_headers, big)).status_code == 413
    assert await public_photos(client) == []


async def test_unknown_photo_is_404_and_roles_are_checked(
    client: httpx.AsyncClient, admin_headers: dict[str, str], customer_headers: dict[str, str]
) -> None:
    calls: list[tuple[str, str, dict[str, str] | None]] = [
        ("PATCH", f"{PHOTOS}/999", {"caption": "x"}),
        ("DELETE", f"{PHOTOS}/999", None),
        ("POST", f"{PHOTOS}/999/move?direction=up", None),
    ]
    for method, url, body in calls:
        assert (await client.request(method, url, json=body)).status_code == 401
        denied = await client.request(method, url, json=body, headers=customer_headers)
        assert denied.status_code == 403
        missing = await client.request(method, url, json=body, headers=admin_headers)
        assert missing.status_code == 404
    assert (await upload(client, None)).status_code == 401
    assert (await upload(client, customer_headers)).status_code == 403
