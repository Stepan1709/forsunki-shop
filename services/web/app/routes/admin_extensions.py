"""Раздел «Расширение» в админке: справочники, которые ведёт администратор.

Главная страница это набор кнопок: «Типы техники» (отдельная страница, она появилась раньше), «Классы товаров»,
«Производители», «Типы» и «Приводы клапана». Типы и приводы у каждого класса товаров свои, поэтому их страницы и
страница производителей показываются «в пределах класса» (вкладки классов). Производитель общий, но привязывается
к классам: добавить нового или привязать существующего. Все изменения идут через админский API: правила (уникальность
названия, запрет удалить используемое значение) выполняются там, здесь показываются понятные сообщения.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse, Response

from app.api_client import ApiError
from app.deps import AdminDep, ApiDep
from app.templating import render

router = APIRouter(prefix="/admin/extensions")

SECTIONS: dict[str, dict[str, Any]] = {
    "classes": {
        "api": "/admin/catalog/classes",
        "scoped": False,
        "title": "Классы товаров",
        "description": "Классы товаров (форсунки, ТНВД и другие): вкладки в магазине. У каждого класса свои типы, "
        "приводы и производители. Класс создаётся здесь, затем для него добавляют типы, приводы и производителей.",
        "added": "Класс добавлен.",
        "deleted": "Класс удалён.",
        "add_title": "Добавить класс",
        "placeholder": "Например, ТНВД",
        "empty": "Классов пока нет.",
    },
    "manufacturers": {
        "api": "/admin/catalog/manufacturers",
        "scoped": True,
        "title": "Производители",
        "description": "Производители выбранного класса: показываются в фильтре магазина и в форме товара. "
        "Один производитель может относиться к нескольким классам.",
        "added": "Производитель добавлен.",
        "deleted": "Производитель удалён.",
        "add_title": "Добавить производителя в класс",
        "placeholder": "Например, Zexel",
        "empty": "В этом классе пока нет производителей.",
    },
    "types": {
        "api": "/admin/catalog/types",
        "scoped": True,
        "title": "Типы",
        "description": "Типы товаров выбранного класса (Common Rail, насос-форсунка; у ТНВД свои): фильтр в магазине, "
        "бейдж в карточке, выбор в форме товара. Порядок здесь это порядок в фильтре.",
        "added": "Тип добавлен.",
        "deleted": "Тип удалён.",
        "add_title": "Добавить тип",
        "placeholder": "Например, Рядный",
        "empty": "В этом классе пока нет типов.",
    },
    "actuators": {
        "api": "/admin/catalog/actuators",
        "scoped": True,
        "title": "Приводы клапана",
        "description": "Приводы выбранного класса (электромагнитный, пьезо...): отдельный признак от типа. "
        "Показываются в фильтре и карточке, в форме товара его можно не указывать.",
        "added": "Привод добавлен.",
        "deleted": "Привод удалён.",
        "add_title": "Добавить привод",
        "placeholder": "Например, Электрогидравлический",
        "empty": "В этом классе пока нет приводов.",
    },
}


def _section(key: str) -> dict[str, Any]:
    section = SECTIONS.get(key)
    if section is None:
        raise HTTPException(status_code=404)
    return section


def _back(key: str, class_slug: str = "") -> Response:
    suffix = f"?class={class_slug}" if class_slug else ""
    return RedirectResponse(f"/admin/extensions/{key}{suffix}", status_code=303)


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


async def _classes(api: ApiDep, wanted: str) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Классы и выбранный (по slug из адреса, иначе первый)."""
    classes: list[dict[str, Any]] = await api.get("/catalog/classes")
    current = next((c for c in classes if c["slug"] == wanted), classes[0] if classes else None)
    return classes, current


@router.get("")
async def extensions_home(request: Request, _admin: AdminDep) -> Response:
    return render(request, "admin/extensions/index.html", {"sections": SECTIONS})


# Настройки сайта (переключатели). Маршруты стоят выше общих `/{key}`, иначе «settings» приняли бы за справочник.
# Тексты главной страницы, подвала и описания: ключ, подпись, предел длины, многострочное ли поле. Пределы совпадают с
# api (HomeTextsIn); пустое поле api заменяет текстом по умолчанию.
HOME_FIELDS: tuple[tuple[str, str, int, bool], ...] = (
    ("home_title", "Заголовок", 160, True),
    ("home_subtitle", "Подзаголовок", 500, True),
    ("home_benefit1_title", "Карточка 1: заголовок", 60, False),
    ("home_benefit1_text", "Карточка 1: текст", 300, True),
    ("home_benefit2_title", "Карточка 2: заголовок", 60, False),
    ("home_benefit2_text", "Карточка 2: текст", 300, True),
    ("home_benefit3_title", "Карточка 3: заголовок", 60, False),
    ("home_benefit3_text", "Карточка 3: текст", 300, True),
    ("home_cta_title", "Нижний синий блок: заголовок", 120, False),
    ("home_cta_text", "Нижний синий блок: текст", 300, True),
    ("home_cta_button", "Нижний синий блок: кнопка", 40, False),
    ("footer_tagline", "Строка в подвале под названием", 120, False),
    ("seo_title", "Вкладка браузера: после названия сайта", 80, False),
    ("seo_description", "Описание для поисковиков и превью ссылок", 300, True),
)


async def _settings_context(api: ApiDep, **extra: Any) -> dict[str, Any]:
    return {
        "items": await api.get("/admin/settings", auth=True),
        "profile": await api.get("/admin/settings/shop", auth=True),
        "home_fields": HOME_FIELDS,
        "form": {},
        "home_form": {},
        **extra,
    }


@router.get("/settings")
async def settings_page(request: Request, api: ApiDep, _admin: AdminDep) -> Response:
    return render(request, "admin/extensions/settings.html", await _settings_context(api))


SHOP_FIELDS = (
    "shop_name",
    "shop_phone",
    "shop_email",
    "shop_address",
    "shop_hours",
    "owner_name",
    "owner_tax_id",
)


@router.post("/settings/shop")
async def settings_shop_save(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    shop_name: Annotated[str, Form()] = "",
    shop_phone: Annotated[str, Form()] = "",
    shop_email: Annotated[str, Form()] = "",
    shop_address: Annotated[str, Form()] = "",
    shop_hours: Annotated[str, Form()] = "",
    owner_name: Annotated[str, Form()] = "",
    owner_tax_id: Annotated[str, Form()] = "",
) -> Response:
    """Сохраняет данные сайта. При ошибке проверки форма показывается заново с введёнными значениями."""
    values = {
        "shop_name": shop_name,
        "shop_phone": shop_phone,
        "shop_email": shop_email,
        "shop_address": shop_address,
        "shop_hours": shop_hours,
        "owner_name": owner_name,
        "owner_tax_id": owner_tax_id,
    }
    try:
        await api.put("/admin/settings/shop", auth=True, json=values)
    except ApiError as exc:
        if exc.status != 422:
            raise
        context = await _settings_context(api, form=values, field_errors=exc.field_errors)
        return render(request, "admin/extensions/settings.html", context, status_code=422)
    request.app.state.shop_profile.invalidate()  # на этом экземпляре новое название видно сразу
    request.state.session.flash("Данные сайта сохранены.", "success")
    return RedirectResponse("/admin/extensions/settings", status_code=303)


@router.post("/settings/home")
async def settings_home_save(request: Request, api: ApiDep, _admin: AdminDep) -> Response:
    """Сохраняет тексты главной страницы. Пустое поле api заменяет текстом по умолчанию."""
    form = await request.form()
    values = {key: str(form.get(key) or "") for key, _label, _max, _area in HOME_FIELDS}
    try:
        await api.put("/admin/settings/home", auth=True, json=values)
    except ApiError as exc:
        if exc.status != 422:
            raise
        context = await _settings_context(api, home_form=values, home_errors=exc.field_errors)
        return render(request, "admin/extensions/settings.html", context, status_code=422)
    request.app.state.shop_profile.invalidate()
    request.state.session.flash("Тексты главной страницы сохранены.", "success")
    return RedirectResponse("/admin/extensions/settings#home-texts", status_code=303)


@router.post("/settings/{setting_key}")
async def settings_switch(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    setting_key: str,
    value: Annotated[str, Form()] = "",
) -> Response:
    """Включает (`value=on`) или выключает настройку; всё остальное считается «выключить»."""
    session = request.state.session
    enabled = value == "on"
    try:
        item = await api.put(f"/admin/settings/{setting_key}", auth=True, json={"value": enabled})
        session.flash(f"«{item['title']}»: {'включено' if enabled else 'выключено'}.", "success")
    except ApiError as exc:
        if exc.status not in (404, 422):
            raise
        session.flash(exc.detail, "error")
    return RedirectResponse("/admin/extensions/settings", status_code=303)


@router.get("/{key}")
async def dictionary_page(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    key: str,
    class_: Annotated[str, Query(alias="class", max_length=100)] = "",
) -> Response:
    section = _section(key)
    context: dict[str, Any] = {"key": key, "section": section}
    if not section["scoped"]:
        context["items"] = await api.get(section["api"], auth=True)
        return render(request, "admin/extensions/dictionary.html", context)

    classes, current = await _classes(api, class_)
    context.update(classes=classes, current=current, items=[])
    if current is None:
        return render(request, "admin/extensions/dictionary.html", context)
    items = await api.get(section["api"], auth=True, params={"class_id": current["id"]})
    context["items"] = items
    if key == "manufacturers":
        # Производители, которых можно привязать к классу: уже существующие, но ещё не входящие в него.
        everyone = await api.get(section["api"], auth=True)
        linked = {m["id"] for m in items}
        context["available"] = [m for m in everyone if m["id"] not in linked]
        return render(request, "admin/extensions/manufacturers.html", context)
    return render(request, "admin/extensions/dictionary.html", context)


@router.post("/{key}")
async def create_item(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    key: str,
    name: Annotated[str, Form()],
    class_id: Annotated[str, Form()] = "",
    class_slug: Annotated[str, Form()] = "",
) -> Response:
    section = _section(key)
    if len(name.strip()) < 2:
        request.state.session.flash("Название не короче 2 символов.", "error")
        return _back(key, class_slug)
    body: dict[str, Any] = {"name": name.strip()}
    if section["scoped"] and class_id.isdigit():
        body["class_id"] = int(class_id)
    await _call(request, api, "POST", section["api"], section["added"], json=body)
    return _back(key, class_slug)


@router.post("/{key}/{item_id}")
async def rename_item(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    key: str,
    item_id: int,
    name: Annotated[str, Form()],
    class_slug: Annotated[str, Form()] = "",
) -> Response:
    section = _section(key)
    if len(name.strip()) < 2:
        request.state.session.flash("Название не короче 2 символов.", "error")
        return _back(key, class_slug)
    await _call(
        request,
        api,
        "PATCH",
        f"{section['api']}/{item_id}",
        "Название сохранено.",
        json={"name": name.strip()},
    )
    return _back(key, class_slug)


@router.post("/{key}/{item_id}/delete")
async def delete_item(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    key: str,
    item_id: int,
    class_slug: Annotated[str, Form()] = "",
) -> Response:
    section = _section(key)
    await _call(request, api, "DELETE", f"{section['api']}/{item_id}", section["deleted"])
    return _back(key, class_slug)


@router.post("/{key}/{item_id}/move")
async def move_item(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    key: str,
    item_id: int,
    direction: Annotated[str, Form()],
    class_slug: Annotated[str, Form()] = "",
) -> Response:
    section = _section(key)
    if direction not in ("up", "down"):
        request.state.session.flash("Неизвестное направление.", "error")
        return _back(key, class_slug)
    # Сообщение об успехе не нужно: порядок виден сразу.
    await _call(
        request,
        api,
        "POST",
        f"{section['api']}/{item_id}/move",
        None,
        params={"direction": direction},
    )
    return _back(key, class_slug)


# ------------------------------------------------------------------------------------ производители и классы
@router.post("/manufacturers/{item_id}/link")
async def link_manufacturer(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    item_id: int,
    class_id: Annotated[int, Form()],
    class_slug: Annotated[str, Form()] = "",
) -> Response:
    """Привязывает существующего производителя к классу."""
    await _call(
        request,
        api,
        "POST",
        f"/admin/catalog/classes/{class_id}/manufacturers/{item_id}",
        "Производитель добавлен в класс.",
    )
    return _back("manufacturers", class_slug)


@router.post("/manufacturers/{item_id}/unlink")
async def unlink_manufacturer(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    item_id: int,
    class_id: Annotated[int, Form()],
    class_slug: Annotated[str, Form()] = "",
) -> Response:
    """Убирает производителя из класса (сам производитель остаётся, у других классов он сохраняется)."""
    await _call(
        request,
        api,
        "DELETE",
        f"/admin/catalog/classes/{class_id}/manufacturers/{item_id}",
        "Производитель убран из класса.",
    )
    return _back("manufacturers", class_slug)
