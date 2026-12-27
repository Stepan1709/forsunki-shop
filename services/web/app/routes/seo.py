"""robots.txt и sitemap.xml. Обслуживаются без сессии: роботам она не нужна."""

from typing import Any

import httpx
import structlog
from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse, Response

from app.config import Settings
from app.seo import robots_txt, sitemap_xml

router = APIRouter()
log = structlog.get_logger("seo")

CACHE = {"Cache-Control": "public, max-age=3600"}


@router.get("/robots.txt")
async def robots(request: Request) -> Response:
    return PlainTextResponse(robots_txt(request.app.state.settings), headers=CACHE)


@router.get("/sitemap.xml")
async def sitemap(request: Request) -> Response:
    settings: Settings = request.app.state.settings
    if not settings.site_indexing:
        return PlainTextResponse("", 404)
    http: httpx.AsyncClient = request.app.state.http
    try:
        classes = (await http.get("/catalog/classes")).raise_for_status().json()
        products: list[dict[str, Any]] = (
            (await http.get("/catalog/sitemap")).raise_for_status().json()
        )
    except httpx.HTTPError as exc:
        # Неполную карту не отдаём: робот решил бы, что товары удалены. На 503 он зайдёт позже.
        log.warning("sitemap_unavailable", error=type(exc).__name__)
        return PlainTextResponse("", 503, headers={"Retry-After": "600"})
    body = sitemap_xml(settings, [c["slug"] for c in classes], products)
    return Response(body, media_type="application/xml", headers=CACHE)
