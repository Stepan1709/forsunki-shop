"""Индексация: закрытый тестовый сервер, основные адреса страниц, robots.txt, карта сайта, коды ответов."""

import re
from collections.abc import AsyncIterator
from xml.etree import ElementTree

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from app.config import Settings
from app.main import create_app
from tests.conftest import login
from tests.fake_api import DICT_CLASSES, FakeApi

SITE = "https://shop.example"


@pytest_asyncio.fixture
async def site(settings: Settings, api: FakeApi) -> AsyncIterator[httpx.AsyncClient]:
    """Боевой сайт, открытый для поисковиков."""
    opened = settings.model_copy(
        update={
            "site_url": SITE,
            "site_indexing": True,
            "yandex_verification": "ya-code",
            "google_verification": "g-code",
        }
    )
    app: FastAPI = create_app(opened, api_transport=api.transport())
    async with app.router.lifespan_context(app):
        await app.state.redis.flushdb()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=SITE
        ) as client:
            yield client


def head(page: str) -> tuple[str | None, str | None]:
    """(robots, canonical) страницы."""
    robots = re.search(r'<meta name="robots" content="([^"]+)"', page)
    canonical = re.search(r'<link rel="canonical" href="([^"]+)"', page)
    return robots and robots.group(1), canonical and canonical.group(1)


async def test_test_server_is_closed_by_default(client: httpx.AsyncClient) -> None:
    for path in ("/", "/shop", "/shop/bosch-0445110183-1", "/repair"):
        assert head((await client.get(path)).text) == ("noindex, nofollow", None), path
    robots = (await client.get("/robots.txt")).text
    assert "Disallow:\n" in robots  # обход разрешён, иначе робот не прочитает noindex
    assert "Sitemap" not in robots
    assert (await client.get("/sitemap.xml")).status_code == 404


@pytest.mark.parametrize(
    ("path", "canonical"),
    [
        ("/", "/"),
        ("/repair?utm_source=ya&yclid=1", "/repair"),
        ("/repair?new=1", "/repair"),
        ("/shop", "/shop"),
        (f"/shop?class={DICT_CLASSES[0]['slug']}", "/shop"),
        ("/shop?class=unknown", "/shop"),
        ("/shop?manufacturer=&q=", "/shop"),
        ("/shop/bosch-0445110183-1?preview=small", "/shop/bosch-0445110183-1"),
    ],
)
async def test_every_page_has_one_main_address(
    site: httpx.AsyncClient, path: str, canonical: str
) -> None:
    assert head((await site.get(path)).text) == (None, SITE + canonical)


async def test_second_class_is_a_separate_page(site: httpx.AsyncClient) -> None:
    slug = DICT_CLASSES[1]["slug"]
    page = (await site.get(f"/shop?class={slug}&utm_source=x")).text
    assert head(page) == (None, f"{SITE}/shop?class={slug}")


@pytest.mark.parametrize(
    "path",
    [
        "/shop?q=0445110183",
        "/shop?manufacturer=bosch",
        "/shop?vehicle=1",
        "/shop?cursor=abc",
        "/login",
        "/register",
        "/request-part",
        "/нет-такой",
    ],
)
async def test_selections_and_service_pages_are_not_indexed(
    site: httpx.AsyncClient, path: str
) -> None:
    assert head((await site.get(path)).text) == ("noindex, follow", None)


async def test_personal_pages_are_not_indexed(site: httpx.AsyncClient) -> None:
    await login(site, "buyer@example.com")
    for path in ("/profile", "/cart"):
        assert head((await site.get(path)).text) == ("noindex, follow", None), path


async def test_robots_and_sitemap(site: httpx.AsyncClient, api: FakeApi) -> None:
    robots = await site.get("/robots.txt")
    assert robots.headers["content-type"].startswith("text/plain")
    assert "Disallow: /admin" in robots.text
    assert "Clean-param: utm_source" in robots.text
    assert f"Sitemap: {SITE}/sitemap.xml" in robots.text
    assert "set-cookie" not in robots.headers

    response = await site.get("/sitemap.xml")
    assert response.headers["content-type"].startswith("application/xml")
    ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    urls = [u.text for u in ElementTree.fromstring(response.text).iter(f"{ns}loc")]  # noqa: S314
    assert {f"{SITE}/", f"{SITE}/shop", f"{SITE}/repair", f"{SITE}/about"} <= set(urls)
    assert f"{SITE}/shop/bosch-0445110183-1" in urls
    assert "<lastmod>2026-12-20</lastmod>" in response.text
    assert len(urls) == len(set(urls))
    # Всё, что в карте, действительно открыто для поиска и это основной адрес.
    for url in urls:
        assert url is not None
        page = await site.get(url.removeprefix(SITE))
        assert page.status_code == 200, url
        assert head(page.text) == (None, url)

    api.down = True
    assert (await site.get("/sitemap.xml")).status_code == 503  # не пустая карта


async def test_verification_codes_are_on_home_page_only(site: httpx.AsyncClient) -> None:
    home = (await site.get("/")).text
    assert '<meta name="yandex-verification" content="ya-code">' in home
    assert '<meta name="google-site-verification" content="g-code">' in home
    assert "ya-code" not in (await site.get("/shop")).text


async def test_duplicate_addresses_redirect_permanently(site: httpx.AsyncClient) -> None:
    for path, target in (
        ("/shop/", "/shop"),
        ("/shop/1//?a=1", "/shop/1?a=1"),
        ("/%D1%8F/", "/%D1%8F"),
    ):
        response = await site.get(path)
        assert (response.status_code, response.headers["location"]) == (301, target)
    www = await site.get("/shop?q=1", headers={"host": "www.shop.example"})
    assert (www.status_code, www.headers["location"]) == (301, f"{SITE}/shop?q=1")
    evil = await site.get("https://shop.example//evil.example/")
    assert evil.status_code == 404
    post = await site.post("/cart/add/", data={})
    assert post.status_code != 301


@pytest.mark.parametrize("path", ["/shop/abc", "/shop/0", "/shop/99999999999999", "/shop/9999"])
async def test_wrong_product_address_is_a_404_page(client: httpx.AsyncClient, path: str) -> None:
    response = await client.get(path)
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("text/html")


async def test_admin_sees_whether_site_is_open(admin: httpx.AsyncClient) -> None:
    page = (await admin.get("/admin/extensions/settings")).text
    assert "SITE_INDEXING=true" in page
