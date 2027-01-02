"""«Мои автомобили» в профиле: добавить, удалить, выбрать автомобиль для подбора, посмотреть детали для него.

Автомобиль выбирается по шагам из базы знаний по технике: марка, её модели, двигатели этой модели. На каждом шаге можно
вписать своё. Модель и двигатель из списка уходят в api как id; вписанный двигатель ищется в справочнике по точному
названию, а если его там нет, сохраняется текстом, и подбор по нему не работает (на странице об этом сказано).
Выбранный автомобиль хранится в сессии: он нужен магазину («Подходит к моему авто») и карточке товара.
"""

from typing import Annotated, Any
from urllib.parse import urlparse

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import RedirectResponse, Response

from app.api_client import ApiError, ApiUnavailable, AuthRequired
from app.deps import ApiDep, UserDep
from app.sessions import Session
from app.templating import PART_KINDS, render

router = APIRouter(prefix="/profile/cars")

SESSION_KEY = "car_id"
OWN = "own"  # пункт списка «Нет в списке, впишу сам»


async def own_vehicles(api: ApiDep, session: Session) -> list[dict[str, Any]]:
    """Автомобили пользователя для страниц, открытых всем. Гостю, при сбое и с истёкшим входом список пуст: магазин и
    карточка товара от этого не должны ломаться."""
    if not session.is_authenticated:
        return []
    try:
        return await api.get_optional("/garage", auth=True)
    except AuthRequired:
        return []


def selected_of(vehicles: list[dict[str, Any]], session: Session) -> dict[str, Any] | None:
    """Автомобиль, выбранный для подбора."""
    return next((v for v in vehicles if v["id"] == session.get(SESSION_KEY)), None)


async def selected_vehicle(api: ApiDep, session: Session) -> dict[str, Any] | None:
    if not session.get(SESSION_KEY):
        return None  # ничего не выбрано: в api не ходим
    return selected_of(await own_vehicles(api, session), session)


def car_text(car: dict[str, Any]) -> str:
    """Автомобиль одной строкой для поля заявки (не длиннее поля)."""
    engine = (car.get("engine") or {}).get("name") or car.get("engine_text") or ""
    parts = (car["make"], car["model"], f"({engine})" if engine else "")
    return " ".join(x for x in parts if x)[:200]


async def cars_for_request(api: ApiDep, session: Session) -> tuple[list[str], str]:
    """Для форм заявок: автомобили из профиля и тот, который подставить сразу (выбранный или единственный)."""
    vehicles = await own_vehicles(api, session)
    chosen = selected_of(vehicles, session)
    if chosen is None and len(vehicles) == 1:
        chosen = vehicles[0]
    return [car_text(v) for v in vehicles], car_text(chosen) if chosen else ""


async def prefill_for_request(api: ApiDep, session: Session) -> tuple[list[str], dict[str, str]]:
    """Для новой заявки: автомобили из профиля и поля, заполненные данными аккаунта. Гость получает пустую форму, при
    сбое форма тоже открывается пустой."""
    cars, current = await cars_for_request(api, session)
    form = {"vehicle": current}
    if session.is_authenticated:
        try:
            me = await api.get("/users/me", auth=True)
        except (ApiError, ApiUnavailable, AuthRequired):
            return cars, form
        form.update({k: me.get(k) or "" for k in ("name", "phone", "email")})
    return cars, form


async def list_vehicles(api: ApiDep) -> list[dict[str, Any]]:
    """Автомобили для страниц, закрытых входом."""
    return await api.get_optional("/garage", auth=True)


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
        found = await api.get_optional("/catalog/engines", params={"q": engine.strip()})
        names = [e["name"] for e in found]
    return render(request, "partials/_engine_options.html", {"names": names})


async def _directory(api: ApiDep, path: str, **params: str) -> list[Any]:
    """Список справочника. Пустой (в том числе при сбое): покупатель вписывает данные сам."""
    return await api.get_optional(path, auth=True, params=params)


@router.get("/picker")
async def car_picker(
    request: Request,
    api: ApiDep,
    _user: UserDep,
    make_pick: Annotated[str, Query(max_length=60)] = "",
    make: Annotated[str, Query(max_length=60)] = "",
    model_id: Annotated[str, Query(max_length=10)] = "",
    model: Annotated[str, Query(max_length=60)] = "",
    engine_id: Annotated[str, Query(max_length=10)] = "",
    engine: Annotated[str, Query(max_length=100)] = "",
) -> Response:
    """Поля выбора автомобиля (HTMX). Значение, не подходящее к предыдущему шагу, сбрасывается: сменили марку, модель
    прежней марки больше не выбрана."""
    makes = await _directory(api, "/vehicles/makes")
    context: dict[str, Any] = {"manual": not makes, "makes": makes, "models": [], "engines": []}
    if make_pick != OWN and make_pick not in {m["name"] for m in makes}:
        make_pick = ""
    if make_pick and make_pick != OWN:
        context["models"] = await _directory(api, "/vehicles/models", make=make_pick)
    if model_id != OWN and model_id not in {str(m["id"]) for m in context["models"]}:
        model_id = ""
    if model_id and model_id != OWN:
        engines = await _directory(api, f"/vehicles/models/{model_id}/engines")
        context["engines"] = engines
        if engine_id != OWN and engine_id not in {str(e["id"]) for e in engines}:
            engine_id = str(engines[0]["id"]) if len(engines) == 1 else ""
    context.update(
        make_pick=make_pick,
        make=make,
        model_id=model_id,
        model=model,
        engine_id=engine_id,
        engine=engine,
    )
    return render(request, "partials/_car_picker.html", context)


@router.get("/{vehicle_id}/parts")
async def vehicle_parts(request: Request, api: ApiDep, _user: UserDep, vehicle_id: int) -> Response:
    """Детали для своего автомобиля. Чужой или без двигателя из справочника: api отвечает 404."""
    data = await api.get(f"/garage/{vehicle_id}/parts", auth=True)
    car = next((v for v in await list_vehicles(api) if v["id"] == vehicle_id), None)
    if car is None:
        raise ApiError(404, "Автомобиль не найден")
    groups = [
        (kind, parts)
        for kind in PART_KINDS
        if (parts := [p for p in data["parts"] if p["kind"] == kind])
    ]
    car_text = f"{car['make']} {car['model']}, {data['engine_name']}"
    return render(
        request,
        "car_parts.html",
        {"car": car, "data": data, "groups": groups, "car_text": car_text},
    )


@router.post("")
async def add_vehicle(
    request: Request,
    api: ApiDep,
    _user: UserDep,
    make_pick: Annotated[str, Form()] = "",
    make: Annotated[str, Form()] = "",
    model_id: Annotated[str, Form()] = "",
    model: Annotated[str, Form()] = "",
    engine_id: Annotated[str, Form()] = "",
    engine: Annotated[str, Form()] = "",
) -> Response:
    session = request.state.session
    body: dict[str, Any]
    if model_id.isdigit():
        body = {"vehicle_model_id": int(model_id)}  # марку и модель api возьмёт из справочника
    else:
        make = (make if make_pick in ("", OWN) else make_pick).strip()
        if len(make) < 2 or not model.strip():
            session.flash("Укажите марку (не короче 2 символов) и модель.", "error")
            return RedirectResponse("/profile#cars", status_code=303)
        body = {"make": make, "model": model.strip()}
    if engine_id.isdigit():
        body["engine_id"] = int(engine_id)
    elif typed := engine.strip():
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
        for engine in await api.get_optional("/catalog/engines", params={"q": typed}):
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
