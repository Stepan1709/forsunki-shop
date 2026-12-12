"""Управление товарами (только администратор): список, создание, правка, картинка.

Роль проверяется дважды: здесь (чтобы не показывать обычному пользователю страницу, которая ему не нужна)
и в api на каждый запрос (настоящая защита). Сайт ничего не решает сам, он только передаёт токен пользователя.
"""

from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, Response

from app.api_client import ApiError
from app.deps import AdminDep, ApiDep
from app.errors import is_htmx
from app.templating import MAX_IMAGE_BYTES, parse_rubles, render

router = APIRouter(prefix="/admin")


@router.get("/products")
async def products(
    request: Request, api: ApiDep, _admin: AdminDep, q: str = "", cursor: str = ""
) -> Response:
    params: dict[str, Any] = {"limit": 20}
    notice = None
    if q.strip():
        if len(q.strip()) >= 3:
            params["q"] = q.strip()
        else:
            notice = "Для поиска введите не менее 3 символов."
    if cursor:
        params["cursor"] = cursor
    page = await api.get("/admin/catalog/injectors", auth=True, params=params)
    context = {"items": page["items"], "next_cursor": page["next_cursor"], "q": q, "notice": notice}
    if is_htmx(request):
        return render(request, "admin/_rows.html", context)
    return render(request, "admin/list.html", context)


async def _form_context(
    api: ApiDep, class_slug: str = "", class_id: int | None = None, **extra: Any
) -> dict[str, Any]:
    """Данные формы товара. Типы, приводы и производители берутся только выбранного класса: типы форсунок не нужны
    ТНВД, а производитель попадает в класс через страницу «Расширение»."""
    classes = await api.get("/catalog/classes")
    current = next(
        (
            c
            for c in classes
            if (c["id"] == class_id if class_id is not None else c["slug"] == class_slug)
        ),
        classes[0] if classes else None,
    )
    scope = {"class": current["slug"]} if current else {}
    return {
        "classes": classes,
        "current_class": current,
        "types": await api.get("/catalog/types", params=scope),
        "actuators": await api.get("/catalog/actuators", params=scope),
        "manufacturers": await api.get("/catalog/manufacturers", params=scope),
        "vehicle_categories": await api.get("/catalog/vehicle-categories"),
        "form_errors": {},
        **extra,
    }


@router.get("/products/new")
async def product_new(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    class_: Annotated[str, Query(alias="class", max_length=100)] = "",
) -> Response:
    context = await _form_context(
        api,
        class_,
        item=None,
        values={
            "stock": "0",
            "price": "",
            "cash_price": "",
            "is_active": True,
            "is_new": False,
            "is_analog": False,
            "vehicle_category_ids": [],
            "type_id": "",
            "condition": "new",
        },
    )
    current = context["current_class"]
    context["values"]["class_id"] = str(current["id"]) if current else ""
    return render(request, "admin/form.html", context)


@router.get("/products/{injector_id}")
async def product_edit(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    injector_id: int,
    analog_q: Annotated[str, Query(max_length=64)] = "",
) -> Response:
    item = await api.get(f"/admin/catalog/injectors/{injector_id}", auth=True)
    values = {
        "oem_number": item["oem_number"],
        "title": item["title"],
        "description": item["description"],
        "manufacturer_id": item["manufacturer"]["id"],
        "class_id": str(item["product_class"]["id"]),
        "type_id": str(item["type"]["id"]),
        "condition": item["condition"],
        "actuator_id": str(item["actuator"]["id"]) if item.get("actuator") else "",
        "price": f"{item['price_kopecks'] / 100:.2f}",
        "cash_price": (
            f"{item['cash_price_kopecks'] / 100:.2f}"
            if item.get("cash_price_kopecks") is not None
            else ""
        ),
        "stock": item["stock"],
        "is_active": item["is_active"],
        "is_new": item.get("is_new", False),
        "is_analog": item.get("is_analog", False),
        "vehicle_category_ids": [str(c["id"]) for c in item.get("vehicle_categories", [])],
        "engines": "\n".join(e["name"] for e in item["engines"]),
    }
    context = await _form_context(api, item["product_class"]["slug"], item=item, values=values)
    # Аналоги: уже связанные товары и (при поиске по артикулу) кандидаты того же класса, которых ещё нет в связях.
    linked = await api.get(f"/admin/catalog/injectors/{injector_id}/analogs", auth=True)
    candidates: list[dict[str, Any]] = []
    analog_notice = None
    if analog_q.strip():
        if len(analog_q.strip()) < 3:
            analog_notice = "Для поиска введите не менее 3 символов."
        else:
            found = await api.get(
                "/admin/catalog/injectors", auth=True, params={"q": analog_q.strip(), "limit": 10}
            )
            taken = {injector_id, *(a["id"] for a in linked)}
            candidates = [
                c
                for c in found["items"]
                if c["id"] not in taken and c["product_class"]["id"] == item["product_class"]["id"]
            ]
    context.update(
        analogs=linked, analog_q=analog_q, analog_candidates=candidates, analog_notice=analog_notice
    )
    return render(request, "admin/form.html", context)


def _payload(form: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """Поля формы -> тело запроса к api. Возвращает также ошибки, найденные до отправки."""
    errors: dict[str, str] = {}
    price = parse_rubles(str(form["price"]))
    if price is None:
        errors["price"] = "Введите цену в рублях, например 45000 или 45000,50"
    # Цена при получении необязательна: пусто значит «отдельной цены нет» (при правке это очищает её).
    cash_price: int | None = None
    cash_raw = str(form.get("cash_price", "")).strip()
    if cash_raw:
        cash_price = parse_rubles(cash_raw)
        if cash_price is None:
            errors["cash_price"] = "Введите цену в рублях или оставьте поле пустым"
        elif price is not None and cash_price > price:
            errors["cash_price"] = "Цена при получении не может быть выше обычной"
    try:
        stock = int(str(form["stock"]))
        if stock < 0:
            raise ValueError
    except ValueError:
        stock = 0
        errors["stock"] = "Остаток — целое число от 0"
    class_raw = str(form["class_id"]).strip()
    class_id = int(class_raw) if class_raw.isdigit() else 0
    if not class_id:
        errors["_"] = "Не выбран класс товара"
    try:
        type_id = int(str(form["type_id"]))
    except ValueError:
        type_id = 0
        errors["type_id"] = "Выберите тип"
    actuator_raw = str(form["actuator_id"]).strip()
    actuator_id = int(actuator_raw) if actuator_raw.isdigit() else None
    try:
        manufacturer_id = int(str(form["manufacturer_id"]))
    except ValueError:
        manufacturer_id = 0
        errors["manufacturer_id"] = "Выберите производителя"
    engines = [line.strip() for line in str(form["engines"]).splitlines() if line.strip()]
    payload = {
        "oem_number": str(form["oem_number"]).strip(),
        "title": str(form["title"]).strip(),
        "description": str(form["description"]).strip(),
        "manufacturer_id": manufacturer_id,
        "class_id": class_id,
        "type_id": type_id,
        "condition": form["condition"],
        "actuator_id": actuator_id,  # пустой выбор = «не указан»; при правке null очищает привод
        "price_kopecks": price if price is not None else 0,
        "cash_price_kopecks": cash_price,
        "stock": stock,
        "is_active": bool(form["is_active"]),
        "is_new": bool(form["is_new"]),
        "is_analog": bool(form["is_analog"]),
        "vehicle_category_ids": [int(v) for v in form["vehicle_category_ids"] if str(v).isdigit()],
        "engines": engines,
    }
    return payload, errors


async def _save(
    request: Request, api: ApiDep, injector_id: int | None, form: dict[str, Any]
) -> Response:
    payload, errors = _payload(form)
    item: dict[str, Any] | None = None
    if injector_id is not None:
        item = await api.get(f"/admin/catalog/injectors/{injector_id}", auth=True)
    if not errors:
        try:
            if injector_id is None:
                saved = await api.post("/admin/catalog/injectors", auth=True, json=payload)
            else:
                saved = await api.patch(
                    f"/admin/catalog/injectors/{injector_id}", auth=True, json=payload
                )
        except ApiError as exc:
            if exc.status not in (404, 409, 422):
                raise
            errors = exc.field_errors or {"_": exc.detail}
            if exc.status == 409:
                errors = {"oem_number": exc.detail}
            if exc.status == 404 and not exc.field_errors:
                errors = {"manufacturer_id": exc.detail}
        else:
            request.state.session.flash("Товар сохранён.", "success")
            return RedirectResponse(f"/admin/products/{saved['id']}", status_code=303)
    values = {**form, "price": form["price"], "engines": form["engines"]}
    class_id_raw = str(form["class_id"])
    context = await _form_context(
        api,
        item["product_class"]["slug"] if item else "",
        int(class_id_raw) if item is None and class_id_raw.isdigit() else None,
        item=item,
        values=values,
        form_errors=errors,
    )
    return render(request, "admin/form.html", context, 422)


def _form(
    oem_number: str,
    title: str,
    description: str,
    manufacturer_id: str,
    type_id: str,
    condition: str,
    actuator_id: str,
    price: str,
    cash_price: str,
    stock: str,
    is_active: str | None,
    is_new: str | None,
    is_analog: str | None,
    vehicle_category_ids: list[str],
    engines: str,
    class_id: str,
) -> dict[str, Any]:
    return {
        "oem_number": oem_number,
        "title": title,
        "description": description,
        "manufacturer_id": manufacturer_id,
        "type_id": type_id,
        "condition": condition,
        "actuator_id": actuator_id,
        "price": price,
        "cash_price": cash_price,
        "stock": stock,
        "is_active": is_active is not None,
        "is_new": is_new is not None,
        "is_analog": is_analog is not None,
        "vehicle_category_ids": vehicle_category_ids,
        "engines": engines,
        "class_id": class_id,
    }


@router.post("/products")
async def product_create(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    oem_number: Annotated[str, Form()],
    title: Annotated[str, Form()],
    manufacturer_id: Annotated[str, Form()],
    type_id: Annotated[str, Form()],
    condition: Annotated[str, Form()],
    price: Annotated[str, Form()],
    stock: Annotated[str, Form()],
    cash_price: Annotated[str, Form()] = "",
    actuator_id: Annotated[str, Form()] = "",
    description: Annotated[str, Form()] = "",
    is_active: Annotated[str | None, Form()] = None,
    is_new: Annotated[str | None, Form()] = None,
    is_analog: Annotated[str | None, Form()] = None,
    vehicle: Annotated[list[str], Form()] = [],  # noqa: B006  (FastAPI копирует значение по умолчанию)
    engines: Annotated[str, Form()] = "",
    class_id: Annotated[str, Form()] = "",
) -> Response:
    form = _form(
        oem_number,
        title,
        description,
        manufacturer_id,
        type_id,
        condition,
        actuator_id,
        price,
        cash_price,
        stock,
        is_active,
        is_new,
        is_analog,
        vehicle,
        engines,
        class_id,
    )
    return await _save(request, api, None, form)


@router.post("/products/{injector_id}")
async def product_update(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    injector_id: int,
    oem_number: Annotated[str, Form()],
    title: Annotated[str, Form()],
    manufacturer_id: Annotated[str, Form()],
    type_id: Annotated[str, Form()],
    condition: Annotated[str, Form()],
    price: Annotated[str, Form()],
    stock: Annotated[str, Form()],
    cash_price: Annotated[str, Form()] = "",
    actuator_id: Annotated[str, Form()] = "",
    description: Annotated[str, Form()] = "",
    is_active: Annotated[str | None, Form()] = None,
    is_new: Annotated[str | None, Form()] = None,
    is_analog: Annotated[str | None, Form()] = None,
    vehicle: Annotated[list[str], Form()] = [],  # noqa: B006  (FastAPI копирует значение по умолчанию)
    engines: Annotated[str, Form()] = "",
    class_id: Annotated[str, Form()] = "",
) -> Response:
    form = _form(
        oem_number,
        title,
        description,
        manufacturer_id,
        type_id,
        condition,
        actuator_id,
        price,
        cash_price,
        stock,
        is_active,
        is_new,
        is_analog,
        vehicle,
        engines,
        class_id,
    )
    return await _save(request, api, injector_id, form)


@router.post("/products/{injector_id}/analogs/{other_id}")
async def analog_add(
    request: Request, api: ApiDep, _admin: AdminDep, injector_id: int, other_id: int
) -> Response:
    """Связывает товары как оригинал и аналог (симметрично; повтор безопасен)."""
    try:
        await api.post(f"/admin/catalog/injectors/{injector_id}/analogs/{other_id}", auth=True)
        request.state.session.flash("Аналог добавлен.", "success")
    except ApiError as exc:
        if exc.status not in (404, 422):
            raise
        request.state.session.flash(exc.detail, "error")
    return RedirectResponse(f"/admin/products/{injector_id}#analogs", status_code=303)


@router.post("/products/{injector_id}/analogs/{other_id}/remove")
async def analog_remove(
    request: Request, api: ApiDep, _admin: AdminDep, injector_id: int, other_id: int
) -> Response:
    await api.delete(f"/admin/catalog/injectors/{injector_id}/analogs/{other_id}", auth=True)
    request.state.session.flash("Связь убрана.", "success")
    return RedirectResponse(f"/admin/products/{injector_id}#analogs", status_code=303)


def _product_page(injector_id: int) -> Response:
    return RedirectResponse(f"/admin/products/{injector_id}", status_code=303)


@router.post("/products/{injector_id}/images")
async def product_images_upload(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    injector_id: int,
    # Пустое поле выбора файла приходит как обычная строка, а не файл: принимаем и его и пропускаем ниже.
    files: Annotated[list[UploadFile | str] | None, File()] = None,
) -> Response:
    """Загружает выбранные файлы по одному (api принимает по одному) и показывает одно итоговое сообщение.

    Скрипт перетаскивания (static/js/image_drop.js) просит ответ в JSON (`Accept: application/json`): без перенаправления
    и без сообщений в сессии, итог по каждому файлу он показывает сам."""
    session = request.state.session
    uploaded = 0
    problems: list[str] = []
    chosen = 0
    for file in files or []:  # без выбранных файлов поле не приходит или приходит пустой строкой
        if isinstance(file, str):
            continue
        # На 1 байт больше лимита: так видно превышение, не читая в память файл любого размера.
        data = await file.read(MAX_IMAGE_BYTES + 1)
        if not data and not file.filename:
            continue  # браузер присылает пустую часть, когда файлы не выбраны
        chosen += 1
        name = file.filename or "файл"
        if not data:
            problems.append(f"{name}: пустой файл")
        elif len(data) > MAX_IMAGE_BYTES:
            problems.append(f"{name}: больше 2 МБ")
        else:
            try:
                await api.post(
                    f"/catalog/injectors/{injector_id}/images",
                    auth=True,
                    files={"file": (name, data, file.content_type or "")},
                )
                uploaded += 1
            except ApiError as exc:
                if exc.status not in (404, 409, 413, 415):
                    raise
                problems.append(exc.detail if exc.status in (404, 409) else f"{name}: {exc.detail}")
                if exc.status in (404, 409):
                    break  # товара нет или лимит достигнут: остальные файлы не отправляем
    if "application/json" in request.headers.get("accept", ""):
        return JSONResponse({"chosen": chosen, "uploaded": uploaded, "problems": problems})
    if not chosen:
        session.flash("Выберите файлы с изображениями.", "error")
    else:
        if uploaded:
            session.flash(f"Загружено изображений: {uploaded}.", "success")
        if problems:
            session.flash("Не загружено: " + "; ".join(problems), "error")
    return _product_page(injector_id)


async def _image_ids(api: ApiDep, injector_id: int) -> list[int]:
    card = await api.get(f"/admin/catalog/injectors/{injector_id}", auth=True)
    return [int(i["id"]) for i in card["images"]]


async def _save_order(
    request: Request, api: ApiDep, injector_id: int, ids: list[int], message: str
) -> None:
    session = request.state.session
    try:
        await api.put(
            f"/catalog/injectors/{injector_id}/images/order", auth=True, json={"image_ids": ids}
        )
        session.flash(message, "success")
    except ApiError as exc:
        if exc.status not in (404, 422):
            raise
        # Список изображений успел измениться (например, его правят в другой вкладке): просто показываем актуальный.
        session.flash("Список изображений изменился, повторите действие.", "error")


@router.post("/products/{injector_id}/images/{image_id}/delete")
async def product_image_delete(
    request: Request, api: ApiDep, _admin: AdminDep, injector_id: int, image_id: int
) -> Response:
    """Удаляет одно изображение. Повтор безопасен: api отвечает 204 и без такого изображения."""
    try:
        await api.delete(f"/catalog/injectors/{injector_id}/images/{image_id}", auth=True)
        request.state.session.flash("Изображение удалено.", "success")
    except ApiError as exc:
        if exc.status != 404:
            raise
        request.state.session.flash(exc.detail, "error")
    return _product_page(injector_id)


@router.post("/products/{injector_id}/images/{image_id}/move")
async def product_image_move(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    injector_id: int,
    image_id: int,
    direction: Annotated[str, Form()],
) -> Response:
    """Сдвигает изображение на одну позицию влево или вправо (меняет местами с соседним)."""
    ids = await _image_ids(api, injector_id)
    if direction not in ("left", "right") or image_id not in ids:
        request.state.session.flash("Изображение не найдено.", "error")
        return _product_page(injector_id)
    index = ids.index(image_id)
    other = index - 1 if direction == "left" else index + 1
    if 0 <= other < len(ids):  # на краю списка ничего не меняется
        ids[index], ids[other] = ids[other], ids[index]
        await _save_order(request, api, injector_id, ids, "Порядок изменён.")
    return _product_page(injector_id)


@router.post("/products/{injector_id}/images/{image_id}/main")
async def product_image_main(
    request: Request, api: ApiDep, _admin: AdminDep, injector_id: int, image_id: int
) -> Response:
    """Делает изображение главным (первым): остальные сдвигаются, порядок между ними сохраняется."""
    ids = await _image_ids(api, injector_id)
    if image_id not in ids:
        request.state.session.flash("Изображение не найдено.", "error")
    elif ids[0] != image_id:
        ids.remove(image_id)
        await _save_order(
            request, api, injector_id, [image_id, *ids], "Главное изображение изменено."
        )
    return _product_page(injector_id)
