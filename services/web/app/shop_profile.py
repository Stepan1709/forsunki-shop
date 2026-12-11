"""Данные сайта (название, контакты, реквизиты): правятся в админке и хранятся в api.

Страницы читают их из `request.state.shop`. Данные берутся из api не на каждый запрос, а из короткого кеша в памяти
процесса: за ~30 секунд изменения доходят до всех экземпляров сайта, а на этом экземпляре кеш сбрасывается сразу после
сохранения. Если api недоступен, остаётся последнее известное значение, а при холодном старте значения по умолчанию из
настроек (SHOP_* в config.py): сайт не должен падать из-за подвала.
"""

import asyncio
import time
from dataclasses import dataclass, fields
from typing import Any

import httpx
import structlog
from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import Settings

log = structlog.get_logger("shop_profile")

TTL_SECONDS = 30.0
FETCH_TIMEOUT_SECONDS = 2.0
# Эти пути обслуживаются без данных сайта: статика, пробы и метрики не должны ходить в api.
_SKIPPED_PREFIXES = ("/static", "/health", "/metrics", "/favicon.ico")


@dataclass(frozen=True)
class ShopInfo:
    shop_name: str
    shop_phone: str = ""
    shop_email: str = ""
    shop_address: str = ""
    shop_hours: str = ""
    owner_name: str = ""
    owner_tax_id: str = ""

    @classmethod
    def from_settings(cls, settings: Settings) -> "ShopInfo":
        return cls(
            shop_name=settings.shop_name,
            shop_phone=settings.shop_phone,
            shop_email=settings.shop_email,
            shop_address=settings.shop_address,
            shop_hours=settings.shop_hours,
        )

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> "ShopInfo":
        names = {f.name for f in fields(cls)}
        return cls(**{k: str(v) for k, v in data.items() if k in names})


class ShopProfileCache:
    def __init__(
        self, http: httpx.AsyncClient, settings: Settings, ttl: float = TTL_SECONDS
    ) -> None:
        self._http = http
        self._ttl = ttl
        self._value = ShopInfo.from_settings(settings)
        self._expires = 0.0
        self._lock = asyncio.Lock()

    def invalidate(self) -> None:
        self._expires = 0.0

    async def get(self) -> ShopInfo:
        if time.monotonic() < self._expires:
            return self._value
        async with self._lock:  # один запрос в api на всех, кому нужны свежие данные
            if time.monotonic() < self._expires:
                return self._value
            try:
                response = await self._http.get("/settings/shop", timeout=FETCH_TIMEOUT_SECONDS)
                response.raise_for_status()
                self._value = ShopInfo.from_api(response.json())
                self._expires = time.monotonic() + self._ttl
            except (httpx.HTTPError, ValueError, TypeError) as exc:
                # Остаётся последнее известное значение; повторять запрос будем не чаще, чем раз в несколько секунд.
                log.warning("shop_profile_unavailable", error=type(exc).__name__)
                self._expires = time.monotonic() + min(self._ttl, 5.0)
        return self._value


def shop_of(request: Request) -> ShopInfo:
    """Данные сайта для текущего запроса (если middleware не отработал, значения по умолчанию из настроек)."""
    found = getattr(request.state, "shop", None)
    if isinstance(found, ShopInfo):
        return found
    return ShopInfo.from_settings(request.app.state.settings)


class ShopProfileMiddleware:
    """Кладёт данные сайта в `request.state.shop`. Чистый ASGI-middleware: ответ не буферизуется."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not scope.get("path", "").startswith(_SKIPPED_PREFIXES):
            cache: ShopProfileCache = scope["app"].state.shop_profile
            scope.setdefault("state", {})["shop"] = await cache.get()
        await self.app(scope, receive, send)
