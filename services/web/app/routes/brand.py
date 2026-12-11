"""Фирменные файлы в корне сайта: /favicon.ico и /site.webmanifest.

Браузеры сами просят /favicon.ico в корне (даже без тега link), а manifest нужен для значка при установке сайта на
телефон. Остальные картинки лежат в /static/brand/. Эти два пути обслуживаются без сессии: запрос иконки от бота
или браузера не должен создавать запись в Redis (см. SessionMiddleware).
"""

from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from app.shop_profile import shop_of

router = APIRouter()

BRAND = Path(__file__).resolve().parent.parent / "static" / "brand"
# Иконка меняется редко: сутки кэша в браузере и на промежуточных серверах.
CACHE = {"Cache-Control": "public, max-age=86400"}
THEME_COLOR = "#263238"  # тёмный графит из фирменной палитры (шапка и подвал)


@router.get("/favicon.ico", include_in_schema=False)
async def favicon() -> Response:
    return FileResponse(BRAND / "favicon.ico", media_type="image/x-icon", headers=CACHE)


@router.get("/site.webmanifest", include_in_schema=False)
async def manifest(request: Request) -> Response:
    name = shop_of(request).shop_name
    body = {
        "name": name,
        "short_name": name,
        "icons": [
            {
                "src": "/static/brand/android-chrome-192x192.png",
                "sizes": "192x192",
                "type": "image/png",
            },
            {
                "src": "/static/brand/android-chrome-512x512.png",
                "sizes": "512x512",
                "type": "image/png",
            },
        ],
        "theme_color": THEME_COLOR,
        "background_color": "#FFFFFF",
        "display": "standalone",
        "start_url": "/",
    }
    return JSONResponse(body, media_type="application/manifest+json", headers=CACHE)
