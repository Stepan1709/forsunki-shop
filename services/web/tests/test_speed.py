"""Кеш статики, лёгкие картинки, маскировка CSRF-токена (ответы сжимаются)."""

import re
from typing import Any

import httpx
import pytest

from app.sessions import mask_token, unmask_token
from tests.conftest import csrf_of
from tests.fake_api import ABOUT, INJECTORS, FakeApi


async def test_static_files_are_cached_forever_by_fingerprint(client: httpx.AsyncClient) -> None:
    page = (await client.get("/")).text
    [url] = re.findall(r'src="(/static/vendor/htmx[^"]+)"', page)
    assert re.fullmatch(r"/static/vendor/htmx\.min\.js\?v=[0-9a-f]{10}", url)
    assert "immutable" in (await client.get(url)).headers["cache-control"]
    plain = await client.get("/static/vendor/htmx.min.js")
    assert plain.headers["cache-control"] == "public, max-age=86400"
    assert "cache-control" not in (await client.get("/static/нет.js")).headers


async def test_tiles_and_card_use_light_copies(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    image = {"id": 5, "url": "http://s3/a.png", "small_url": "http://s3/a.w480.webp"}
    ready: dict[str, Any] = {
        "image_url": image["url"],
        "image_small_url": image["small_url"],
        "images": [{**image, "large_url": "http://s3/a.w1200.webp"}],
    }
    monkeypatch.setitem(INJECTORS, 1, {**INJECTORS[1], **ready})
    shop = (await client.get("/shop")).text
    assert 'src="http://s3/a.w480.webp"' in shop
    card = (await client.get("/shop/bosch-0445110183-1")).text
    assert 'src="http://s3/a.w1200.webp"' in card
    assert 'property="og:image" content="http://s3/a.png"' in card  # мессенджерам исходник


async def test_workshop_photo_offers_sizes(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = {
        "id": 7,
        "url": "http://s3/p.jpg",
        "small_url": "http://s3/p.w480.webp",
        "large_url": "http://s3/p.w1200.webp",
        "caption": "Стенд",
    }
    monkeypatch.setitem(ABOUT, "photos", [photo])
    page = (await client.get("/about")).text
    assert 'srcset="http://s3/p.w480.webp 480w, http://s3/p.w1200.webp 1200w"' in page
    assert 'href="http://s3/p.jpg"' in page  # по нажатию открывается полный кадр


def test_csrf_mask() -> None:
    masked = mask_token("секрет-1")
    assert masked != mask_token("секрет-1")
    assert unmask_token(masked) == "секрет-1"
    for broken in ("", "zz", "abc", "00", masked[:-2]):
        assert unmask_token(broken) != "секрет-1"


async def test_csrf_token_changes_on_every_page_and_all_of_them_work(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    first, second = [csrf_of((await client.get("/login")).text) for _ in range(2)]
    assert first != second
    for token in (first, second):
        response = await client.post(
            "/login", data={"email": "x@example.com", "password": "нет", "csrf_token": token}
        )
        assert response.status_code != 403
