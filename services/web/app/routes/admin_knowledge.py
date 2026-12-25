"""База знаний по технике (только администратор): спорные строки, двигатели с деталями, чего не хватает покупателям.

Данные загружаются файлом (команда import-vehicles), а здесь принимаются решения: показать спорное или скрыть ошибочное.
Страницы работают без JavaScript: каждая кнопка это обычная форма.
"""

import re
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import RedirectResponse, Response

from app.api_client import ApiError
from app.deps import AdminDep, ApiDep
from app.templating import render

router = APIRouter(prefix="/admin/knowledge")

_API = "/admin/vehicles"
_DONE = {
    "confirmed": "Теперь покупатели это видят.",
    "hidden": "Скрыто от покупателей.",
    "": "Решение отменено.",
}


@router.get("")
async def disputed_page(request: Request, api: ApiDep, _admin: AdminDep) -> Response:
    data = await api.get(f"{_API}/disputed", auth=True)
    return render(request, "admin/knowledge/disputed.html", data)


@router.get("/engines")
async def engines_page(
    request: Request, api: ApiDep, _admin: AdminDep, q: Annotated[str, Query(max_length=100)] = ""
) -> Response:
    items: list[dict[str, Any]] = await api.get(f"{_API}/engines", auth=True, params={"q": q})
    return render(request, "admin/knowledge/engines.html", {"items": items, "q": q})


@router.get("/engines/{engine_id}")
async def engine_page(request: Request, api: ApiDep, _admin: AdminDep, engine_id: int) -> Response:
    item = await api.get(f"{_API}/engines/{engine_id}", auth=True)
    return render(request, "admin/knowledge/engine.html", {"item": item})


@router.get("/missing")
async def missing_page(request: Request, api: ApiDep, _admin: AdminDep) -> Response:
    items: list[dict[str, Any]] = await api.get(f"{_API}/missing", auth=True)
    return render(request, "admin/knowledge/missing.html", {"items": items})


@router.post("/{what}/{row_id}/review")
async def review(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    what: Literal["parts", "links"],
    row_id: int,
    review: Annotated[str, Form()] = "",
    back: Annotated[str, Form()] = "",
) -> Response:
    # Возврат только на страницы этого раздела: адрес из формы не должен уводить на чужой сайт.
    if not re.fullmatch(r"/admin/knowledge(/engines/\d+)?", back):
        back = "/admin/knowledge"
    session = request.state.session
    if review not in _DONE:
        session.flash("Неизвестное решение.", "error")
        return RedirectResponse(back, status_code=303)
    try:
        await api.put(f"{_API}/{what}/{row_id}/review", auth=True, json={"review": review or None})
        session.flash(_DONE[review], "success")
    except ApiError as exc:
        if exc.status != 404:
            raise
        session.flash(exc.detail, "error")
    # На странице двигателя возвращаемся к той же строке; в очереди спорного она уже ушла в «решено».
    anchor = f"#{what}-{row_id}" if back != "/admin/knowledge" else ""
    return RedirectResponse(back + anchor, status_code=303)
