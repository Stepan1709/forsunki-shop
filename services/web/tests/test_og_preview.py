"""Превью ссылки в мессенджерах (Open Graph): логотип на обычных страницах, фото товара на карточке, два размера."""

import re
import struct
from pathlib import Path

import httpx

from tests.fake_api import INJECTORS

BRAND = Path(__file__).resolve().parents[1] / "app" / "static" / "brand"
SITE = "http://localhost:8000"  # значение SITE_URL по умолчанию


def meta(page: str, prop: str) -> str | None:
    found = re.search(rf'<meta (?:property|name)="{re.escape(prop)}" content="([^"]*)"', page)
    return found.group(1) if found else None


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", data[16:24])
    return width, height


# ------------------------------------------------------------------------------------ файлы
def test_preview_images_have_the_declared_sizes() -> None:
    assert png_size(BRAND / "og-image.png") == (1200, 630)
    assert png_size(BRAND / "og-image-square.png") == (600, 600)


# ------------------------------------------------------------------------------------ обычные страницы
async def test_public_pages_use_the_logo_banner_with_absolute_urls(
    client: httpx.AsyncClient,
) -> None:
    for path in ("/", "/shop", "/repair", "/about"):
        page = (await client.get(path)).text
        assert meta(page, "og:image") == f"{SITE}/static/brand/og-image.png", path
        assert meta(page, "og:image:width") == "1200", path
        assert meta(page, "og:image:height") == "630", path
        assert meta(page, "og:url") == f"{SITE}{path}", path
        assert meta(page, "og:type") == "website", path
        assert meta(page, "og:site_name") == "Forsunki", path
        assert meta(page, "twitter:card") == "summary_large_image", path
        assert meta(page, "og:title"), path
        assert meta(page, "og:description"), path


async def test_title_and_description_come_from_the_page(client: httpx.AsyncClient) -> None:
    page = (await client.get("/repair")).text
    assert "Ремонт" in (meta(page, "og:title") or "")
    assert "топливной аппаратуры" in (meta(page, "og:description") or "")


async def test_small_preview_uses_the_square_logo(client: httpx.AsyncClient) -> None:
    page = (await client.get("/shop?preview=small")).text
    assert meta(page, "og:image") == f"{SITE}/static/brand/og-image-square.png"
    assert meta(page, "og:image:width") == "600"
    assert (
        meta(page, "og:url") == f"{SITE}/shop?preview=small"
    )  # другая ссылка: у мессенджера отдельный кеш превью
    assert meta(page, "twitter:card") == "summary"


async def test_other_query_parameters_are_not_part_of_the_canonical_url(
    client: httpx.AsyncClient,
) -> None:
    page = (await client.get("/shop?q=0445&manufacturer=bosch")).text
    assert meta(page, "og:url") == f"{SITE}/shop"


async def test_site_url_setting_is_used_for_absolute_links(
    client: httpx.AsyncClient, app: object
) -> None:
    app.state.settings.site_url = "https://example.org/"  # type: ignore[attr-defined]
    page = (await client.get("/")).text
    assert meta(page, "og:image") == "https://example.org/static/brand/og-image.png"
    assert meta(page, "og:url") == "https://example.org/"


# ------------------------------------------------------------------------------------ товар
async def test_product_page_previews_the_product_photo(
    client: httpx.AsyncClient, api: object
) -> None:
    INJECTORS[1]["image_url"] = "https://storage.example/forsunki-images/injectors/1/a.png"
    try:
        page = (await client.get("/shop/bosch-0445110183-1")).text
    finally:
        INJECTORS[1].pop("image_url", None)
    assert meta(page, "og:image") == "https://storage.example/forsunki-images/injectors/1/a.png"
    assert meta(page, "og:type") == "product"
    assert meta(page, "og:image:width") is None  # размеры чужой картинки неизвестны
    assert "Форсунка Bosch 0445110183" in (meta(page, "og:title") or "")
    description = meta(page, "og:description") or ""
    assert "Bosch 0 445 110 183" in description
    assert "45" in description
    assert "₽" in description


async def test_product_without_photo_falls_back_to_the_logo(client: httpx.AsyncClient) -> None:
    page = (await client.get("/shop/bosch-0445110183-1")).text
    assert meta(page, "og:image") == f"{SITE}/static/brand/og-image.png"
    assert meta(page, "og:type") == "product"


async def test_product_text_is_escaped_in_meta_tags(client: httpx.AsyncClient) -> None:
    INJECTORS[2]["is_active"] = True
    try:
        page = (await client.get("/shop/denso-0950005550-2")).text
    finally:
        INJECTORS[2]["is_active"] = False
    title = meta(page, "og:title") or ""
    assert "<b>" not in page.split("</head>")[0]  # теги из данных не попадают в разметку head
    assert "&lt;b&gt;095000&lt;/b&gt;" in title
