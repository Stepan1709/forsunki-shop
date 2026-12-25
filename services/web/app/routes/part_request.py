"""Заявка на товар: форма для товара, которого нет в наличии (или который нужно дозаказать).

В меню этой страницы нет: попасть сюда можно только по кнопкам (баннер в магазине, пустой результат поиска, карточка
товара). Поэтому и в
статистике посещений она не учитывается (см. `_IGNORED_PREFIXES` в stats.py).
"""

import re
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import Response

from app.api_client import ApiError, ApiUnavailable
from app.deps import ApiDep
from app.errors import is_htmx
from app.legal import CONSENT_REQUIRED
from app.routes.garage import selected_vehicle
from app.templating import CONDITION_LABELS, render

router = APIRouter(prefix="/request-part")

_PAGE = "request_part.html"
_FORM = "partials/_part_form.html"
_DONE = "partials/_part_done.html"


def _car_text(car: dict[str, Any] | None) -> str:
    """Автомобиль из «Моих автомобилей» одной строкой для поля заявки."""
    if not car:
        return ""
    engine = (car.get("engine") or {}).get("name") or car.get("engine_text") or ""
    return " ".join(x for x in (car["make"], car["model"], f"({engine})" if engine else "") if x)


def _search_field(q: str) -> str:
    """В какое поле заявки положить строку поиска: магазин ищет и по артикулу, и по двигателю.

    Правило простое и может ошибиться, но поле видно и его можно поправить."""
    compact = re.sub(r"[\s\-./]", "", q)
    digits = sum(c.isdigit() for c in compact)
    if compact.isascii() and (digits >= 5 or (compact.isdigit() and digits >= 4)):
        return "part_article"  # 0 445 110 183, A2C59513556, 095000-5550
    if not digits and re.search("[а-яё]", q, re.IGNORECASE):
        return "part_name"  # «распылитель»
    return "vehicle"  # OM651, Sprinter 2.1 CDI


async def _names(
    api: ApiDep, path: str, wanted: list[str], product_class: str = "", key: str = "slug"
) -> list[str]:
    """Названия выбранных значений фильтра. Неизвестные пропускаются; без справочника заявку заполнят руками."""
    if not any(wanted):
        return []
    try:
        params = {"class": product_class} if product_class else {}
        items: list[dict[str, Any]] = await api.get(path, params=params)
    except (ApiError, ApiUnavailable):
        return []
    return [str(i["name"]) for i in items if str(i[key]) in wanted]


@router.get("")
async def part_request_page(
    request: Request,
    api: ApiDep,
    injector_id: Annotated[int | None, Query(ge=1)] = None,
    # Параметры поиска магазина (те же имена, что у /shop): ими заполняется форма, если ничего не нашлось.
    q: str = "",
    class_: Annotated[str, Query(alias="class")] = "",
    manufacturer: str = "",
    type: str = "",
    actuator: str = "",
    condition: str = "",
    vehicle: Annotated[list[str], Query()] = [],  # noqa: B006  (FastAPI копирует значение по умолчанию)
    # Деталь из базы знаний по технике: готовые тексты полей.
    article: str = "",
    maker: str = "",
    name: str = "",
    car: str = "",
) -> Response:
    form: dict[str, Any] = {
        "vehicle": _car_text(await selected_vehicle(api, request.state.session))
    }
    item = None
    if injector_id is not None:
        # Снятый с продажи или несуществующий товар: api отвечает 404, и страница тоже 404, а не пустая форма.
        item = await api.get(f"/catalog/injectors/{injector_id}")
        form.update(
            injector_id=item["id"],
            part_article=item["oem_number"],
            part_manufacturer=item["manufacturer"]["name"],
            part_name=item["title"],
        )
    elif article:
        form.update(part_article=article[:100], part_manufacturer=maker[:100], part_name=name[:200])
        if car:
            form["vehicle"] = car[:200]
    else:
        kind = await _names(api, "/catalog/classes", [class_])
        kind += await _names(api, "/catalog/types", [type], class_)
        brand = await _names(api, "/catalog/manufacturers", [manufacturer], class_)
        details = {
            "Привод": await _names(api, "/catalog/actuators", [actuator], class_),
            "Состояние": [CONDITION_LABELS[condition]] if condition in CONDITION_LABELS else [],
            "Тип техники": await _names(api, "/catalog/vehicle-categories", vehicle, key="id"),
        }
        form.update(
            part_name=", ".join(kind),
            part_manufacturer=", ".join(brand),
            comment="\n".join(f"{k}: {', '.join(v)}" for k, v in details.items() if v),
        )
        # Последней: то, что человек написал сам, важнее подставленного (автомобиля из профиля, класса товара).
        if q := q.strip()[:100]:
            form[_search_field(q)] = q
    # Ключ идемпотентности создаётся при показе формы: двойной клик не создаст вторую заявку.
    return render(request, _PAGE, {"idem": str(uuid.uuid4()), "form": form, "item": item})


@router.post("")
async def part_request_submit(
    request: Request,
    api: ApiDep,
    name: Annotated[str, Form()] = "",
    phone: Annotated[str, Form()] = "",
    email: Annotated[str, Form()] = "",
    injector_id: Annotated[str, Form()] = "",
    part_article: Annotated[str, Form()] = "",
    part_manufacturer: Annotated[str, Form()] = "",
    part_name: Annotated[str, Form()] = "",
    quantity: Annotated[str, Form()] = "",
    vehicle: Annotated[str, Form()] = "",
    comment: Annotated[str, Form()] = "",
    website: Annotated[str, Form()] = "",  # поле-ловушка для ботов
    idem: Annotated[str, Form()] = "",
    consent: Annotated[str, Form()] = "",  # галочка согласия на обработку персональных данных
) -> Response:
    form: dict[str, Any] = {
        "name": name,
        "phone": phone,
        "email": email,
        "injector_id": injector_id,
        "part_article": part_article,
        "part_manufacturer": part_manufacturer,
        "part_name": part_name,
        "quantity": quantity,
        "vehicle": vehicle,
        "comment": comment,
        "consent": bool(consent.strip()),  # галочка остаётся отмеченной при ошибке
    }
    try:
        key = str(uuid.UUID(idem))
    except ValueError:
        key = str(uuid.uuid4())

    errors = _validate(form)
    if errors:
        return _failure(request, form, key, "Проверьте поля формы", errors, 422)

    payload: dict[str, Any] = {
        k: (v.strip() or None)
        for k, v in form.items()
        if k not in ("injector_id", "quantity", "consent") and isinstance(v, str)
    }
    payload["consent"] = True
    payload["injector_id"] = int(injector_id) if injector_id.isdigit() else None
    payload["quantity"] = int(quantity)
    payload["website"] = website
    try:
        await api.post("/part-requests", json=payload, headers={"Idempotency-Key": key})
    except ApiError as exc:
        if exc.status not in (404, 409, 422, 429):
            raise
        message = "Этот товар уже снят с продажи." if exc.status == 404 else exc.detail
        if exc.status == 422:
            message = "Проверьте поля формы"
        return _failure(
            request, form, key, message, exc.field_errors, 429 if exc.status == 429 else 422
        )
    if is_htmx(request):
        return render(request, _DONE)
    return render(request, _PAGE, {"idem": key, "form": {}, "done": True})


def _validate(form: dict[str, Any]) -> dict[str, str]:
    """Те же правила, что в api, чтобы показать понятное сообщение у нужного поля (api остаётся главным)."""
    errors: dict[str, str] = {}
    if len(form["name"].strip()) < 2:
        errors["name"] = "Укажите имя"
    if not form["phone"].strip() and not form["email"].strip():
        errors["phone"] = "Укажите телефон или email, чтобы мы могли связаться с вами"
    if not (
        form["part_article"].strip()
        or form["part_manufacturer"].strip()
        or form["part_name"].strip()
    ):
        errors["part_name"] = "Укажите артикул, производителя или название товара"
    if not form["consent"]:
        errors["consent"] = CONSENT_REQUIRED
    quantity = form["quantity"].strip()
    if not quantity.isdigit() or not 1 <= int(quantity) <= 999:
        errors["quantity"] = "Укажите количество: от 1 до 999"
    return errors


def _failure(
    request: Request,
    form: dict[str, Any],
    key: str,
    error: str,
    field_errors: dict[str, str],
    status: int,
) -> Response:
    context = {"idem": key, "form": form, "error": error, "field_errors": field_errors}
    if is_htmx(request):
        return render(request, _FORM, context, status_code=200)
    return render(request, _PAGE, context, status)
