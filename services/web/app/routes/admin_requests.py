"""Новая заявка в админке: сотрудник записывает её со слов клиента, который позвонил.

Сначала ищем человека по телефону, почте или имени: данные клиента или аккаунта подставляются в форму. Если его нет,
поля заполняют вручную. Всё работает без JavaScript.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse, Response

from app.api_client import ApiError
from app.deps import ApiDep, StaffDep
from app.templating import render

router = APIRouter(prefix="/admin/repair/requests/new")

_API = "/admin/repair"
KINDS = {"repair": "На ремонт", "part": "На товар"}


def _page(request: Request, context: dict[str, Any], status: int = 200) -> Response:
    base: dict[str, Any] = {
        "kinds": KINDS,
        "q": "",
        "found": [],
        "chosen": None,
        "cars": [],
        "notice": None,
    }
    return render(request, "admin/clients/request_new.html", {**base, **context}, status)


def _typed(q: str) -> dict[str, str]:
    """Никого не нашли: введённое в поиск остаётся в форме, чтобы не набирать второй раз."""
    if "@" in q:
        return {"email": q}
    return {"phone": q} if any(c.isdigit() for c in q) else {"name": q}


@router.get("")
async def new_request(
    request: Request, api: ApiDep, _staff: StaffDep, kind: str = "", q: str = "", pick: str = ""
) -> Response:
    q = q.strip()[:100]
    found: list[dict[str, Any]] = []
    notice: str | None = None
    if q:
        try:
            found = await api.get(f"{_API}/contacts", auth=True, params={"q": q})
        except ApiError as exc:
            if exc.status != 422:
                raise
            notice = "Введите не менее 3 символов: телефон, почту или имя."
        else:
            if not found:
                notice = "Такого человека ещё не было: заполните данные ниже."
    chosen = next((p for p in found if p["id"] == pick), found[0] if len(found) == 1 else None)
    form: dict[str, Any] = {}
    cars: list[str] = []
    if chosen:
        form = {k: chosen[k] or "" for k in ("name", "phone", "email")}
        cars = chosen["vehicles"]
        if len(cars) == 1:
            form["vehicle"] = cars[0]
    elif q and not found:
        form = _typed(q)
    return _page(
        request,
        {
            "kind": kind if kind in KINDS else "repair",
            "q": q,
            "found": found,
            "chosen": chosen,
            "notice": notice,
            "form": form,
            "cars": cars,
            # Ключ создаётся при показе формы: двойное нажатие не создаст вторую заявку.
            "idem": str(uuid.uuid4()),
        },
    )


def _errors(kind: str, form: dict[str, str]) -> dict[str, str]:
    """Понятные сообщения у полей; окончательно данные проверяет api."""
    errors: dict[str, str] = {}
    if len(form["name"]) < 2:
        errors["name"] = "Укажите имя"
    if not form["phone"] and not form["email"]:
        errors["phone"] = "Укажите телефон или почту"
    if kind == "repair":
        if len(form["vehicle"]) < 2:
            errors["vehicle"] = "Укажите автомобиль или двигатель"
        if len(form["description"]) < 3:
            errors["description"] = "Опишите, что случилось"
        return errors
    if not (form["part_article"] or form["part_manufacturer"] or form["part_name"]):
        errors["part_name"] = "Укажите артикул, производителя или название товара"
    if not form["quantity"].isdecimal() or not 1 <= int(form["quantity"]) <= 999:
        errors["quantity"] = "Укажите количество: от 1 до 999"
    return errors


@router.post("")
async def create_request(
    request: Request,
    api: ApiDep,
    _staff: StaffDep,
    kind: Annotated[str, Form()] = "repair",
    name: Annotated[str, Form()] = "",
    phone: Annotated[str, Form()] = "",
    email: Annotated[str, Form()] = "",
    vehicle: Annotated[str, Form()] = "",
    injector: Annotated[str, Form()] = "",
    description: Annotated[str, Form()] = "",
    part_article: Annotated[str, Form()] = "",
    part_manufacturer: Annotated[str, Form()] = "",
    part_name: Annotated[str, Form()] = "",
    quantity: Annotated[str, Form()] = "",
    idem: Annotated[str, Form()] = "",
) -> Response:
    kind = kind if kind in KINDS else "repair"
    form = {"name": name, "phone": phone, "email": email, "vehicle": vehicle}
    if kind == "repair":
        form |= {"injector": injector, "description": description}
    else:
        form |= {
            "part_article": part_article,
            "part_manufacturer": part_manufacturer,
            "part_name": part_name,
            "quantity": quantity,
            "comment": description,
        }
    form = {k: v.strip() for k, v in form.items()}
    try:
        key = str(uuid.UUID(idem))
    except ValueError:
        key = str(uuid.uuid4())

    errors = _errors(kind, form)
    message = "Проверьте поля формы"
    if not errors:
        body: dict[str, Any] = {k: v or None for k, v in form.items()}
        if kind == "part":
            body["quantity"] = int(form["quantity"])
        try:
            made = await api.post(
                f"{_API}/requests/{kind}", auth=True, json=body, headers={"Idempotency-Key": key}
            )
        except ApiError as exc:
            if exc.status not in (409, 422):
                raise
            errors = exc.field_errors
            message = message if errors else exc.detail
        else:
            sent = " Клиенту отправлено письмо." if form["email"] else ""
            request.state.session.flash(f"Заявка создана.{sent}", "success")
            return RedirectResponse(
                f"/admin/repair/requests?kind={kind}#request-{made['id']}", status_code=303
            )
    context = {"kind": kind, "form": form, "idem": key, "error": message, "field_errors": errors}
    return _page(request, context, 422)
