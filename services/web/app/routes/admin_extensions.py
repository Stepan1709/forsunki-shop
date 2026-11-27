"""Раздел «Расширение» в админке: справочники, которые ведёт администратор.

Главная страница это набор кнопок: «Типы техники» (отдельная страница, она появилась раньше), «Производители»,
«Типы форсунок», «Приводы клапана». Три последних устроены одинаково, поэтому обслуживаются одним набором маршрутов
и одним шаблоном, а различаются описанием в `SECTIONS`. Все изменения идут через админский API: правила (уникальность
названия, запрет удалить используемое значение) выполняются там, здесь показываются понятные сообщения.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from app.api_client import ApiError
from app.deps import AdminDep, ApiDep
from app.templating import render

router = APIRouter(prefix="/admin/extensions")

SECTIONS: dict[str, dict[str, Any]] = {
    "manufacturers": {
        "api": "/admin/catalog/manufacturers",
        "title": "Производители",
        "description": "Производители форсунок: показываются в фильтре магазина и в карточке товара, "
        "доступны в форме товара. Список идёт по алфавиту.",
        "added": "Производитель добавлен.",
        "deleted": "Производитель удалён.",
        "add_title": "Добавить производителя",
        "placeholder": "Например, Zexel",
        "empty": "Производителей пока нет.",
    },
    "types": {
        "api": "/admin/catalog/types",
        "title": "Типы форсунок",
        "description": "Тип форсунки (Common Rail, насос-форсунка...): фильтр в магазине, бейдж в карточке, "
        "выбор в форме товара. Порядок здесь это порядок в фильтре.",
        "added": "Тип добавлен.",
        "deleted": "Тип удалён.",
        "add_title": "Добавить тип форсунки",
        "placeholder": "Например, Насос-форсунка PDE",
        "empty": "Типов пока нет.",
    },
    "actuators": {
        "api": "/admin/catalog/actuators",
        "title": "Приводы клапана",
        "description": "Привод клапана форсунки (электромагнитный, пьезо...): отдельный признак от типа. "
        "Показывается в фильтре и карточке, в форме товара его можно не указывать.",
        "added": "Привод добавлен.",
        "deleted": "Привод удалён.",
        "add_title": "Добавить привод",
        "placeholder": "Например, Электрогидравлический",
        "empty": "Приводов пока нет.",
    },
}


def _section(key: str) -> dict[str, Any]:
    section = SECTIONS.get(key)
    if section is None:
        raise HTTPException(status_code=404)
    return section


def _back(key: str) -> Response:
    return RedirectResponse(f"/admin/extensions/{key}", status_code=303)


async def _call(
    request: Request, api: ApiDep, method: str, path: str, ok: str | None, **kwargs: Any
) -> None:
    """Вызов API. Ожидаемые отказы (дубль названия, значение используется) показываем сообщением."""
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
async def extensions_home(request: Request, _admin: AdminDep) -> Response:
    return render(request, "admin/extensions/index.html", {"sections": SECTIONS})


@router.get("/{key}")
async def dictionary_page(request: Request, api: ApiDep, _admin: AdminDep, key: str) -> Response:
    section = _section(key)
    items = await api.get(section["api"], auth=True)
    return render(
        request,
        "admin/extensions/dictionary.html",
        {"key": key, "section": section, "items": items},
    )


@router.post("/{key}")
async def create_item(
    request: Request, api: ApiDep, _admin: AdminDep, key: str, name: Annotated[str, Form()]
) -> Response:
    section = _section(key)
    if len(name.strip()) < 2:
        request.state.session.flash("Название не короче 2 символов.", "error")
        return _back(key)
    await _call(request, api, "POST", section["api"], section["added"], json={"name": name.strip()})
    return _back(key)


@router.post("/{key}/{item_id}")
async def rename_item(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    key: str,
    item_id: int,
    name: Annotated[str, Form()],
) -> Response:
    section = _section(key)
    if len(name.strip()) < 2:
        request.state.session.flash("Название не короче 2 символов.", "error")
        return _back(key)
    await _call(
        request,
        api,
        "PATCH",
        f"{section['api']}/{item_id}",
        "Название сохранено.",
        json={"name": name.strip()},
    )
    return _back(key)


@router.post("/{key}/{item_id}/delete")
async def delete_item(
    request: Request, api: ApiDep, _admin: AdminDep, key: str, item_id: int
) -> Response:
    section = _section(key)
    await _call(request, api, "DELETE", f"{section['api']}/{item_id}", section["deleted"])
    return _back(key)


@router.post("/{key}/{item_id}/move")
async def move_item(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    key: str,
    item_id: int,
    direction: Annotated[str, Form()],
) -> Response:
    section = _section(key)
    if direction not in ("up", "down"):
        request.state.session.flash("Неизвестное направление.", "error")
        return _back(key)
    # Сообщение об успехе не нужно: порядок виден сразу.
    await _call(
        request,
        api,
        "POST",
        f"{section['api']}/{item_id}/move",
        None,
        params={"direction": direction},
    )
    return _back(key)
