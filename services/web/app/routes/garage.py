"""«Мои автомобили» в профиле: добавить, удалить, выбрать автомобиль для подбора товаров.

Двигатель вводится текстом с подсказками из справочника (datalist). Если введённое название точно совпадает с двигателем
справочника, автомобиль привязывается к нему и по нему подбираются товары; иначе двигатель сохраняется текстом и подбор
по нему не работает (на странице об этом сказано). Выбранный автомобиль хранится в сессии: он нужен магазину
(«Подходит к моему авто») и карточке товара (бейдж совместимости).
"""

from typing import Annotated, Any
from urllib.parse import urlparse

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import RedirectResponse, Response

from app.api_client import ApiError, ApiUnavailable, AuthRequired
from app.deps import ApiDep, UserDep
from app.sessions import Session
from app.templating import render

router = APIRouter(prefix="/profile/cars")

SESSION_KEY = "car_id"


async def selected_vehicle(api: ApiDep, session: Session) -> dict[str, Any] | None:
    """Выбранный автомобиль пользователя или None (гость, ничего не выбрано, api недоступен).

    Магазин и карточка товара от этого не должны ломаться, поэтому любые сбои api превращаются в «автомобиля нет»."""
    if not session.is_authenticated:
        return None
    car_id = session.get(SESSION_KEY)
    if not car_id:
        return None
    try:
        vehicles: list[dict[str, Any]] = await api.get("/garage", auth=True)
    except (ApiError, ApiUnavailable, AuthRequired):
        return None
    return next((v for v in vehicles if v["id"] == car_id), None)


async def list_vehicles(api: ApiDep) -> list[dict[str, Any]]:
    try:
        vehicles: list[dict[str, Any]] = await api.get("/garage", auth=True)
    except (ApiError, ApiUnavailable):
        return []
    return vehicles


def _safe_next(target: str) -> str:
    """Возврат только на страницы магазина: произвольный адрес из формы не используем (открытый редирект)."""
    parsed = urlparse(target)
    if parsed.scheme or parsed.netloc or not (target == "/shop" or target.startswith("/shop?")):
        return "/profile"
    return target


@router.get("/engines")
async def engine_options(
    request: Request, api: ApiDep, engine: Annotated[str, Query(max_length=64)] = ""
) -> Response:
    """Подсказки двигателей (HTMX): список option для datalist. Для гостя и короткого запроса список пуст."""
    names: list[str] = []
    if len(engine.strip()) >= 2 and request.state.session.is_authenticated:
        try:
            found = await api.get("/catalog/engines", params={"q": engine.strip()})
            names = [e["name"] for e in found]
        except (ApiError, ApiUnavailable):
            names = []
    return render(request, "partials/_engine_options.html", {"names": names})


@router.post("")
async def add_vehicle(
    request: Request,
    api: ApiDep,
    _user: UserDep,
    make: Annotated[str, Form()],
    model: Annotated[str, Form()],
    engine: Annotated[str, Form()] = "",
) -> Response:
    session = request.state.session
    if len(make.strip()) < 2 or not model.strip():
        session.flash("Укажите марку (не короче 2 символов) и модель.", "error")
        return RedirectResponse("/profile#cars", status_code=303)
    body: dict[str, Any] = {"make": make.strip(), "model": model.strip()}
    typed = engine.strip()
    if typed:
        body.update(await _engine_fields(api, typed))
    try:
        created = await api.post("/garage", auth=True, json=body)
    except ApiError as exc:
        if exc.status not in (404, 409, 422):
            raise
        session.flash(exc.detail, "error")
        return RedirectResponse("/profile#cars", status_code=303)
    session.set(SESSION_KEY, created["id"])  # новый автомобиль сразу становится выбранным
    session.flash("Автомобиль добавлен.", "success")
    return RedirectResponse("/profile#cars", status_code=303)


async def _engine_fields(api: ApiDep, typed: str) -> dict[str, Any]:
    """Точное совпадение с двигателем справочника (без учёта регистра) даёт engine_id, иначе двигатель сохраняется текстом."""
    if len(typed) >= 2:
        try:
            found = await api.get("/catalog/engines", params={"q": typed})
        except (ApiError, ApiUnavailable):
            found = []
        for engine in found:
            if engine["name"].casefold() == typed.casefold():
                return {"engine_id": engine["id"]}
    return {"engine_text": typed}


@router.post("/{vehicle_id}/delete")
async def delete_vehicle(
    request: Request, api: ApiDep, _user: UserDep, vehicle_id: int
) -> Response:
    session = request.state.session
    try:
        await api.delete(f"/garage/{vehicle_id}", auth=True)
        session.flash("Автомобиль удалён.", "success")
    except ApiError as exc:
        if exc.status != 404:
            raise
        session.flash("Автомобиль не найден.", "error")
    if session.get(SESSION_KEY) == vehicle_id:
        session.pop(SESSION_KEY)
    return RedirectResponse("/profile#cars", status_code=303)


@router.post("/select")
async def select_vehicle(
    request: Request,
    api: ApiDep,
    _user: UserDep,
    car_id: Annotated[str, Form()] = "",
    next: Annotated[str, Form()] = "/profile",
) -> Response:
    """Выбирает автомобиль для подбора (пустое значение снимает выбор). Чужой или несуществующий id не принимается."""
    session = request.state.session
    if not car_id.isdigit():
        session.pop(SESSION_KEY)
    else:
        owned = {v["id"] for v in await list_vehicles(api)}
        if int(car_id) in owned:
            session.set(SESSION_KEY, int(car_id))
        else:
            session.pop(SESSION_KEY)
            session.flash("Автомобиль не найден.", "error")
    return RedirectResponse(_safe_next(next), status_code=303)
