"""Типы техники в админке: добавить, переименовать, поменять порядок, удалить (только администратор).

Список используется как фильтр в магазине и как выбор в форме товара. Все изменения идут через админский API;
здесь проверяются только очевидные ошибки формы.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse, Response

from app.api_client import ApiError
from app.deps import AdminDep, ApiDep
from app.templating import render

router = APIRouter(prefix="/admin/categories")

_API = "/admin/catalog/vehicle-categories"
BACK = "/admin/categories"


def _back() -> Response:
    return RedirectResponse(BACK, status_code=303)


async def _call(
    request: Request, api: ApiDep, method: str, path: str, ok: str | None, **kwargs: Any
) -> None:
    """Вызов API. Ожидаемые отказы (дубль названия, тип уже удалён) показываем сообщением."""
    session = request.state.session
    try:
        await api.request(method, path, auth=True, **kwargs)
        if ok:
            session.flash(ok, "success")
    except ApiError as exc:
        if exc.status not in (404, 409, 422):
            raise
        session.flash(exc.detail, "error")


@router.get("")
async def categories_page(request: Request, api: ApiDep, _admin: AdminDep) -> Response:
    categories = await api.get(_API, auth=True)
    return render(request, "admin/categories.html", {"categories": categories})


@router.post("")
async def create_category(
    request: Request, api: ApiDep, _admin: AdminDep, name: Annotated[str, Form()]
) -> Response:
    if len(name.strip()) < 2:
        request.state.session.flash("Название не короче 2 символов.", "error")
        return _back()
    await _call(request, api, "POST", _API, "Тип техники добавлен.", json={"name": name.strip()})
    return _back()


@router.post("/{category_id}")
async def rename_category(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    category_id: int,
    name: Annotated[str, Form()],
) -> Response:
    if len(name.strip()) < 2:
        request.state.session.flash("Название не короче 2 символов.", "error")
        return _back()
    await _call(
        request,
        api,
        "PATCH",
        f"{_API}/{category_id}",
        "Название сохранено.",
        json={"name": name.strip()},
    )
    return _back()


@router.post("/{category_id}/delete")
async def delete_category(
    request: Request, api: ApiDep, _admin: AdminDep, category_id: int
) -> Response:
    await _call(request, api, "DELETE", f"{_API}/{category_id}", "Тип техники удалён.")
    return _back()


@router.post("/{category_id}/move")
async def move_category(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    category_id: int,
    direction: Annotated[str, Form()],
) -> Response:
    if direction not in ("up", "down"):
        request.state.session.flash("Неизвестное направление.", "error")
        return _back()
    # Сообщение об успехе не нужно: порядок виден сразу.
    await _call(
        request, api, "POST", f"{_API}/{category_id}/move", None, params={"direction": direction}
    )
    return _back()
