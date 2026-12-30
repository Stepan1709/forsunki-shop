"""Услуги ремонта и цены (только администратор): таблица на странице «Ремонт».

Все изменения идут через админский API. Страница работает без JavaScript: каждая кнопка это обычная форма.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse, Response

from app.admin_actions import act, move
from app.deps import AdminDep, ApiDep
from app.templating import render

router = APIRouter(prefix="/admin/services")

BACK = "/admin/services"
_API = "/admin/repair-services"


def _back() -> Response:
    return RedirectResponse(BACK, status_code=303)


@router.get("")
async def services_page(request: Request, api: ApiDep, _admin: AdminDep) -> Response:
    items: list[dict[str, Any]] = await api.get(_API, auth=True)
    return render(request, "admin/services.html", {"items": items})


@router.post("")
async def service_add(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    title: Annotated[str, Form()] = "",
    price: Annotated[str, Form()] = "",
) -> Response:
    await act(
        request,
        api,
        "POST",
        _API,
        "Услуга добавлена.",
        json={"title": title.strip(), "price": price.strip()},
    )
    return _back()


@router.post("/{service_id}")
async def service_update(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    service_id: int,
    title: Annotated[str, Form()] = "",
    price: Annotated[str, Form()] = "",
) -> Response:
    await act(
        request,
        api,
        "PATCH",
        f"{_API}/{service_id}",
        "Услуга сохранена.",
        json={"title": title.strip(), "price": price.strip()},
    )
    return _back()


@router.post("/{service_id}/delete")
async def service_delete(
    request: Request, api: ApiDep, _admin: AdminDep, service_id: int
) -> Response:
    await act(request, api, "DELETE", f"{_API}/{service_id}", "Услуга удалена.")
    return _back()


@router.post("/{service_id}/move")
async def service_move(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    service_id: int,
    direction: Annotated[str, Form()] = "",
) -> Response:
    await move(request, api, f"{_API}/{service_id}/move", direction)
    return _back()
