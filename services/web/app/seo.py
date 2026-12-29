"""Что показывать поисковикам: основной адрес страницы (canonical), запрет индексации, robots.txt и карта сайта.

Служебные страницы закрываются через noindex, а не через robots.txt: запрет в robots.txt не даёт роботу прочитать noindex,
и адрес всё равно может попасть в выдачу. В robots.txt остаётся только то, что роботу незачем даже открывать.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlencode
from xml.sax.saxutils import escape

from fastapi import Request
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import Settings
from app.product_url import product_path

# Личные и служебные страницы: в поиске им делать нечего.
_PRIVATE_PATHS = (
    "/admin",
    "/profile",
    "/orders",
    "/cart",
    "/login",
    "/register",
    "/request-part",
    "/verify-email",
    "/forgot-password",
    "/reset-password",
)
# Параметры, которые превращают магазин в выборку: таких адресов бесконечно много, и все они повторяют товары.
_SHOP_FILTERS = frozenset(
    {"manufacturer", "type", "condition", "actuator", "vehicle", "fit", "q", "cursor"}
)
# Метки, не меняющие содержимое страницы. Яндексу говорим о них прямо, Google справляется по canonical.
_CLEAN_PARAMS = (
    "utm_source&utm_medium&utm_campaign&utm_content&utm_term&yclid&ysclid&gclid&preview&new"
)

# Страницы карты сайта, кроме магазина: он добавляется вместе с классами товаров.
_PAGES = ("/", "/repair", "/about")


@dataclass(frozen=True)
class Seo:
    robots: str | None  # содержимое meta robots; None: индексировать можно
    canonical: str | None


def _under(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(path == p or path.startswith(p + "/") for p in prefixes)


def seo_for(
    request: Request, settings: Settings, *, status: int, shop_classes: list[str] | None = None
) -> Seo:
    """`shop_classes`: классы товаров по порядку; первый магазин показывает и без параметра `class`."""
    path = request.url.path
    if not settings.site_indexing:
        return Seo("noindex, nofollow", None)
    if status >= 400 or _under(path, _PRIVATE_PATHS):
        return Seo("noindex, follow", None)
    site = settings.site_url.rstrip("/")
    if path == "/shop":
        if any(request.query_params.get(name) for name in _SHOP_FILTERS):
            return Seo("noindex, follow", None)
        product_class = request.query_params.get("class")
        if product_class in (shop_classes or [])[1:]:
            return Seo(None, f"{site}/shop?{urlencode({'class': product_class})}")
    return Seo(None, site + path)


def robots_txt(settings: Settings) -> str:
    if not settings.site_indexing:
        # Обход не запрещаем: иначе робот не увидит noindex и может оставить адрес в выдаче без описания.
        return "User-agent: *\nDisallow:\n"
    site = settings.site_url.rstrip("/")
    return "\n".join(
        [
            "User-agent: *",
            "Disallow: /admin",
            "Disallow: /cart/badge",
            f"Clean-param: {_CLEAN_PARAMS}",
            "",
            f"Sitemap: {site}/sitemap.xml",
            "",
        ]
    )


def sitemap_xml(settings: Settings, classes: list[str], products: list[dict[str, Any]]) -> str:
    """Карта сайта. Предел одного файла 50 000 адресов, api отдаёт не больше 45 000 товаров."""
    site = settings.site_url.rstrip("/")
    urls: list[tuple[str, str | None]] = [(site + path, None) for path in _PAGES]
    urls.append((f"{site}/shop", None))
    urls += [(f"{site}/shop?{urlencode({'class': c})}", None) for c in classes[1:]]
    for product in products:
        changed = datetime.fromisoformat(product["updated_at"]).date().isoformat()
        path = product_path(product["id"], product["manufacturer_slug"], product["oem_number"])
        urls.append((site + path, changed))
    rows = [
        f"<url><loc>{escape(url)}</loc>{f'<lastmod>{changed}</lastmod>' if changed else ''}</url>"
        for url, changed in urls
    ]
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(rows)
        + "\n</urlset>\n"
    )


class CanonicalAddressMiddleware:
    """Один адрес у каждой страницы: `/shop/` ведёт на `/shop`, а `www.домен` на домен. Постоянно (301)."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self._site = settings.site_url.rstrip("/")
        self._www = "www." + self._site.partition("://")[2]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in ("GET", "HEAD"):
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        host = dict(scope["headers"]).get(b"host", b"").decode("latin-1").lower()
        # «//evil.example/» после обрезки стал бы ссылкой на чужой сайт, поэтому такие адреса не трогаем.
        clean = path.rstrip("/") if path != "/" and not path.startswith("//") else path
        if host != self._www and clean == path:
            await self.app(scope, receive, send)
            return
        raw = scope.get("raw_path", path.encode()).partition(b"?")[0]
        target = (raw.rstrip(b"/") if clean != path else raw) or b"/"
        location = (self._site.encode() if host == self._www else b"") + target
        if scope["query_string"]:
            location += b"?" + scope["query_string"]
        await send(
            {
                "type": "http.response.start",
                "status": 301,
                "headers": [(b"location", location), (b"content-length", b"0")],
            }
        )
        await send({"type": "http.response.body", "body": b""})
