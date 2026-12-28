"""Фирменный стиль: фавикон, manifest, логотип в шапке и подвале."""

import struct

import httpx
import pytest

PAGES = ["/", "/shop", "/login", "/register", "/repair", "/about", "/такой-страницы-нет"]
SIZES = {
    "favicon-16x16.png": 16,
    "favicon-32x32.png": 32,
    "favicon-48x48.png": 48,
    "apple-touch-icon.png": 180,
    "android-chrome-192x192.png": 192,
    "android-chrome-512x512.png": 512,
    "logo-256.png": 256,
    "logo-512.png": 512,
}


def png_size(data: bytes) -> tuple[int, int]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "это не PNG"
    width, height = struct.unpack(">II", data[16:24])
    return width, height


# ------------------------------------------------------------------------------------ /favicon.ico
async def test_favicon_is_served_from_the_root(client: httpx.AsyncClient) -> None:
    response = await client.get("/favicon.ico")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/x-icon"
    assert response.content[:4] == b"\x00\x00\x01\x00"  # заголовок формата ICO
    assert "max-age" in response.headers["cache-control"]


async def test_favicon_and_manifest_do_not_create_a_session(client: httpx.AsyncClient) -> None:
    for path in ("/favicon.ico", "/site.webmanifest"):
        response = await client.get(path)
        assert "set-cookie" not in response.headers, path  # гостевая сессия в Redis им не нужна
    page = await client.get("/")
    assert "set-cookie" in page.headers  # обычная страница по-прежнему получает сессию


# ------------------------------------------------------------------------------------ manifest
async def test_manifest_describes_the_site_and_its_icons(client: httpx.AsyncClient) -> None:
    response = await client.get("/site.webmanifest")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/manifest+json")
    manifest = response.json()
    assert manifest["name"] == "Forsunki"
    assert manifest["theme_color"] == "#263238"
    assert manifest["start_url"] == "/"
    assert {icon["sizes"] for icon in manifest["icons"]} == {"192x192", "512x512"}
    for icon in manifest["icons"]:
        image = await client.get(icon["src"])
        assert image.status_code == 200, icon["src"]
        width = int(icon["sizes"].split("x")[0])
        assert png_size(image.content) == (width, width)


# ------------------------------------------------------------------------------------ теги в head
@pytest.mark.parametrize("path", PAGES)
async def test_every_page_has_icon_tags(client: httpx.AsyncClient, path: str) -> None:
    page = (await client.get(path)).text  # в том числе страница ошибки 404
    assert '<link rel="icon" href="/favicon.ico" sizes="48x48">' in page
    assert 'sizes="32x32" href="/static/brand/favicon-32x32.png"' in page
    assert 'sizes="16x16" href="/static/brand/favicon-16x16.png"' in page
    assert '<link rel="apple-touch-icon" href="/static/brand/apple-touch-icon.png">' in page
    assert '<link rel="manifest" href="/site.webmanifest">' in page
    assert '<meta name="theme-color" content="#263238">' in page


async def test_icon_tags_are_the_same_for_a_logged_in_user(buyer: httpx.AsyncClient) -> None:
    page = (await buyer.get("/profile")).text
    assert 'rel="manifest"' in page
    assert "/static/brand/apple-touch-icon.png" in page


# ------------------------------------------------------------------------------------ файлы
@pytest.mark.parametrize(("name", "size"), list(SIZES.items()))
async def test_brand_images_are_served_with_right_sizes(
    client: httpx.AsyncClient, name: str, size: int
) -> None:
    response = await client.get(f"/static/brand/{name}")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert png_size(response.content) == (size, size)


async def test_ico_file_has_three_sizes(client: httpx.AsyncClient) -> None:
    data = (await client.get("/favicon.ico")).content
    count = struct.unpack("<H", data[4:6])[0]
    sizes = {(data[6 + 16 * i], data[7 + 16 * i]) for i in range(count)}
    assert sizes == {(16, 16), (32, 32), (48, 48)}


# ------------------------------------------------------------------------------------ логотип
async def test_logo_is_in_header_and_footer(client: httpx.AsyncClient) -> None:
    page = (await client.get("/")).text
    header = page[: page.index("</header>")]
    footer = page[page.index("<footer") :]
    assert "/static/brand/logo-108.webp?v=" in header
    assert "/static/brand/logo-108.webp?v=" in footer
    assert 'alt=""' in header  # название магазина рядом, картинка декоративная
