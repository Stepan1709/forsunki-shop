"""Лёгкие копии картинок: делает воркер, показывает api, удаляются вместе с исходником."""

from io import BytesIO
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from PIL import Image

from app.core.images import VARIANT_WIDTHS, variant_key
from app.modules.catalog.models import InjectorImage
from app.worker.image_variants import ImageVariantMaker, make_variants
from tests.integration.test_catalog_images import add_image


def picture(width: int, height: int, fmt: str = "PNG", mode: str = "RGB", **kwargs: Any) -> bytes:
    buffer = BytesIO()
    image = Image.effect_noise((width, height), 60).convert(mode)
    if mode == "RGBA":
        image.putalpha(100)
    image.save(buffer, fmt, **kwargs)
    return buffer.getvalue()


def maker(app: FastAPI) -> ImageVariantMaker:
    from app.core.cache import Cache

    resources = app.state.resources
    return ImageVariantMaker(resources.session_factory, resources.storage, Cache(resources.redis))


# ------------------------------------------------------------------------------------ сжатие
def test_copies_are_smaller_and_keep_proportions() -> None:
    source = picture(1600, 800)
    variants = make_variants(source)
    assert set(variants) == set(VARIANT_WIDTHS)
    for width, data in variants.items():
        with Image.open(BytesIO(data)) as image:
            assert image.format == "WEBP"
            assert image.size == (width, width // 2)
        assert len(data) < len(source)


def test_small_image_is_not_stretched_and_transparency_stays() -> None:
    for data in make_variants(picture(200, 100, mode="RGBA")).values():
        with Image.open(BytesIO(data)) as image:
            assert image.size == (200, 100)
            assert image.has_transparency_data


def test_phone_photo_is_rotated_and_loses_metadata() -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # снято боком
    exif[0x010F] = "Phone"
    for data in make_variants(picture(3000, 1500, "JPEG", exif=exif)).values():
        with Image.open(BytesIO(data)) as image:
            assert image.height == 2 * image.width
            assert image.width in VARIANT_WIDTHS
            assert not image.getexif()


def test_huge_image_is_rejected_before_unpacking() -> None:
    buffer = BytesIO()
    Image.new("1", (6000, 6000)).save(
        buffer, "PNG"
    )  # весит килобайты, распакованная сотни мегабайт
    with pytest.raises(ValueError, match="слишком большое"):
        make_variants(buffer.getvalue())


# ------------------------------------------------------------------------------------ воркер
async def test_worker_makes_copies_and_catalog_shows_them(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    injector_id = catalog["bosch_new"]
    added = await add_image(client, injector_id, picture(900, 600), "image/png", admin_headers)
    assert added.status_code == 201
    url = f"/catalog/injectors/{injector_id}"
    before = (await client.get(url)).json()  # ответ попал в кэш
    assert before["image_url"]
    assert before["image_small_url"] is None

    assert await maker(app).run_once() == 1
    assert await maker(app).run_once() == 0
    after = (await client.get(url)).json()
    assert after["images"][0]["large_url"]
    async with httpx.AsyncClient() as plain:
        for link in (after["image_small_url"], after["images"][0]["large_url"]):
            response = await plain.get(link)
            assert response.status_code == 200
            assert response.headers["content-type"] == "image/webp"

    async with app.state.resources.session_factory() as session:
        image = await session.get(InjectorImage, after["images"][0]["id"])
        key = image.image_key
    storage = app.state.resources.storage
    names = [key, *(variant_key(key, w) for w in VARIANT_WIDTHS)]
    assert all([await storage.exists(n) for n in names])
    deleted = await client.delete(
        f"/catalog/injectors/{injector_id}/images/{after['images'][0]['id']}", headers=admin_headers
    )
    assert deleted.status_code == 204
    assert not any([await storage.exists(n) for n in names])


async def test_broken_file_does_not_block_the_rest(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    injector_id = catalog["bosch_new"]
    broken = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    for data in (broken, picture(300, 300)):
        await add_image(client, injector_id, data, "image/png", admin_headers)
    assert await maker(app).run_once() == 2
    images = (await client.get(f"/catalog/injectors/{injector_id}")).json()["images"]
    assert [bool(i["small_url"]) for i in images] == [False, True]
    assert await maker(app).run_once() == 0  # к битому файлу не возвращаемся


async def test_workshop_photo(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    files = {"file": ("p.jpg", picture(1500, 1000, "JPEG"), "image/jpeg")}
    added = await client.post("/admin/content/photos", files=files, headers=admin_headers)
    assert added.status_code == 201, added.text
    assert (await client.get("/content/about")).json()["photos"][0]["small_url"] is None
    assert await maker(app).run_once() == 1
    assert (await client.get("/content/about")).json()["photos"][0]["large_url"]
