"""Главная, страница ремонта, пробы здоровья."""

import contextlib
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import JSONResponse, Response
from redis.exceptions import RedisError

from app.api_client import ApiError, ApiUnavailable
from app.deps import ApiDep
from app.errors import is_htmx
from app.legal import CONSENT_REQUIRED, POLICY_DATE, PRIVACY_DATE
from app.markup import HOME, Crumb, city_of, repair_service, website
from app.routes.garage import cars_for_request
from app.shop_profile import shop_of
from app.templating import render

router = APIRouter()
health_router = APIRouter(prefix="/health")


async def repair_context(request: Request, api: ApiDep) -> dict[str, Any]:
    """Общее для всех ответов страницы ремонта: цены, крошки и разметка услуг."""
    services = await repair_services(api)
    shop = shop_of(request)
    return {
        "services": services,
        "city": city_of(shop),
        "crumbs": [HOME, Crumb("Ремонт", "/repair")],
        "schema": [repair_service(services, shop, request.app.state.settings)],
    }


async def repair_services(api: ApiDep) -> list[dict[str, Any]]:
    """Услуги и цены для таблицы на странице «Ремонт» (правятся в админке). Если api не ответил, таблица скрывается."""
    try:
        items: list[dict[str, Any]] = await api.get("/repair-services")
    except (ApiError, ApiUnavailable):
        return []
    return items


@router.get("/")
async def home(request: Request, api: ApiDep) -> Response:
    featured: list[dict[str, object]] = []
    # Витрина не обязательна: главная должна открываться и при сбое каталога.
    # Блок «Новинки каталога»: товары с отметкой «Новинка» (как в /shop), а не просто любые товары в состоянии
    # «новая». Раньше брался фильтр condition=new, поэтому бейдж «Новинка» был лишь у части карточек.
    with contextlib.suppress(ApiError, ApiUnavailable):
        featured = (await api.get("/catalog/new"))[:4]
    brands: list[dict[str, object]] = []
    with contextlib.suppress(ApiError, ApiUnavailable):
        brands = await api.get("/catalog/manufacturers")
    schema = [website(shop_of(request), request.app.state.settings)]
    return render(request, "index.html", {"featured": featured, "brands": brands, "schema": schema})


@router.get("/privacy")
async def privacy_page(request: Request) -> Response:
    return render(request, "privacy.html", {"policy_date": PRIVACY_DATE})


@router.get("/consent")
async def consent_page(request: Request) -> Response:
    return render(request, "consent.html", {"policy_date": POLICY_DATE})


@router.get("/repair")
async def repair_page(request: Request, api: ApiDep) -> Response:
    # Ключ идемпотентности создаётся при показе формы: повторная отправка той же формы (двойной клик,
    # «обновить страницу») не создаст вторую заявку.
    cars, current_car = await cars_for_request(api, request.state.session)
    context = {
        **await repair_context(request, api),
        "idem": str(uuid.uuid4()),
        "form": {"vehicle": current_car},
        "cars": cars,
    }
    return render(request, "repair.html", context)


async def _repair_failure(
    request: Request,
    api: ApiDep,
    key: str,
    form: dict[str, Any],
    error: str,
    field_errors: dict[str, str],
    status: int,
) -> Response:
    """Форма заявки с сообщением об ошибке: введённое не теряется, галочка согласия остаётся как была."""
    cars, _ = await cars_for_request(api, request.state.session)
    context = {
        **await repair_context(request, api),
        "cars": cars,
        "idem": key,
        "form": form,
        "error": error,
        "field_errors": field_errors,
    }
    if is_htmx(request):
        return render(request, "partials/_repair_form.html", context, status_code=200)
    return render(request, "repair.html", context, status)


@router.post("/repair")
async def repair_submit(
    request: Request,
    api: ApiDep,
    name: Annotated[str, Form()] = "",
    phone: Annotated[str, Form()] = "",
    email: Annotated[str, Form()] = "",
    vehicle: Annotated[str, Form()] = "",
    injector: Annotated[str, Form()] = "",
    description: Annotated[str, Form()] = "",
    website: Annotated[str, Form()] = "",  # поле-ловушка для ботов, человек его не видит
    idem: Annotated[str, Form()] = "",
    consent: Annotated[str, Form()] = "",  # галочка согласия на обработку персональных данных
) -> Response:
    form = {
        "name": name,
        "phone": phone,
        "email": email,
        "vehicle": vehicle,
        "injector": injector,
        "description": description,
    }
    try:
        key = str(uuid.UUID(idem))
    except ValueError:
        key = str(uuid.uuid4())
    consented = bool(consent.strip())
    form_view: dict[str, Any] = {
        **form,
        "consent": consented,
    }  # галочка остаётся отмеченной при ошибке
    if not consented:
        return await _repair_failure(
            request, api, key, form_view, CONSENT_REQUIRED, {"consent": CONSENT_REQUIRED}, 422
        )
    payload: dict[str, Any] = {k: (v.strip() or None) for k, v in form.items()}
    payload["website"] = website
    payload["consent"] = True
    try:
        await api.post("/repair-requests", json=payload, headers={"Idempotency-Key": key})
    except ApiError as exc:
        if exc.status not in (422, 429, 409):
            raise
        return await _repair_failure(
            request,
            api,
            key,
            form_view,
            exc.detail if exc.status != 422 else "Проверьте поля формы",
            exc.field_errors,
            429 if exc.status == 429 else 422,
        )
    if is_htmx(request):
        return render(request, "partials/_repair_done.html")
    return render(
        request,
        "repair.html",
        {**await repair_context(request, api), "idem": key, "form": {}, "done": True},
    )


@health_router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@health_router.get("/ready")
async def ready(request: Request) -> Response:
    """Готов, если доступны Redis (сессии) и api. Каждая проверка ограничена по времени."""
    checks: dict[str, str] = {}
    try:
        await request.app.state.redis.ping()
        checks["redis"] = "ok"
    except (RedisError, OSError):
        checks["redis"] = "fail"
    try:
        response = await request.app.state.http.get("/health/live", timeout=2.0)
        checks["api"] = "ok" if response.status_code == 200 else "fail"
    except Exception:
        checks["api"] = "fail"
    healthy = all(v == "ok" for v in checks.values())
    return JSONResponse(
        {"status": "ok" if healthy else "degraded", "checks": checks},
        status_code=200 if healthy else 503,
    )
