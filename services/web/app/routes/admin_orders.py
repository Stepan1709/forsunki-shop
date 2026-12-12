"""Раздел «Заказы» в админке: список, заказ с оплатой при получении (продлить срок, подтвердить оплату).

Доступ администратору и мастеру (мастер заказывает детали для ремонта). Настоящая проверка роли и все правила (срок не дальше предела, подтвердить можно
только оплату при получении, закрытый заказ оплатить нельзя) выполняются в api; здесь собираем форму и показываем
понятные сообщения об отказах.
"""

import re
import uuid
from datetime import date, datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import RedirectResponse, Response

from app.api_client import ApiError
from app.deps import ApiDep, StaffDep
from app.templating import render

router = APIRouter(prefix="/admin/orders")

_MSK = ZoneInfo("Europe/Moscow")
_STATUS_FILTER = {
    "": "Все",
    "PENDING_PAYMENT": "Ожидают оплаты",
    "PAID": "Оплачены",
    "CANCELLED": "Отменены",
    "EXPIRED": "Истекли",
    "PAYMENT_FAILED": "Платёж отклонён",
}
_METHOD_FILTER = {"": "Любой способ", "online": "Онлайн", "cash": "При получении"}
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _back(order_id: uuid.UUID) -> Response:
    return RedirectResponse(f"/admin/orders/{order_id}", status_code=303)


@router.get("")
async def orders_list(
    request: Request,
    api: ApiDep,
    _staff: StaffDep,
    status: Annotated[str, Query()] = "",
    method: Annotated[str, Query()] = "",
    cursor: Annotated[str, Query()] = "",
) -> Response:
    params: dict[str, object] = {"limit": 20}
    if status in _STATUS_FILTER and status:
        params["status"] = status
    if method in _METHOD_FILTER and method:
        params["payment_method"] = method
    if cursor:
        params["cursor"] = cursor
    page = await api.get("/admin/orders", auth=True, params=params)
    return render(
        request,
        "admin/orders/list.html",
        {
            "orders": page["items"],
            "next_cursor": page["next_cursor"],
            "status": status,
            "method": method,
            "status_filter": _STATUS_FILTER,
            "method_filter": _METHOD_FILTER,
        },
    )


@router.get("/{order_id}")
async def order_detail(
    request: Request, api: ApiDep, _staff: StaffDep, order_id: uuid.UUID
) -> Response:
    order = await api.get(f"/admin/orders/{order_id}", auth=True)
    return render(request, "admin/orders/detail.html", {"order": order})


@router.post("/{order_id}/extend")
async def extend(
    request: Request,
    api: ApiDep,
    _staff: StaffDep,
    order_id: uuid.UUID,
    add_days: Annotated[str, Form()] = "",
    until: Annotated[str, Form()] = "",
) -> Response:
    """Продление: на N дней или до даты (конец выбранного дня по московскому времени)."""
    session = request.state.session
    body: dict[str, object]
    if until.strip():
        if not _DATE.fullmatch(until.strip()):
            session.flash("Дата должна быть в формате ГГГГ-ММ-ДД.", "error")
            return _back(order_id)
        day = date.fromisoformat(until.strip())
        body = {"until": datetime(day.year, day.month, day.day, 23, 59, tzinfo=_MSK).isoformat()}
    elif add_days.strip().isdigit() and 1 <= int(add_days) <= 365:
        body = {"add_days": int(add_days)}
    else:
        session.flash("Укажите число дней (1–365) или дату.", "error")
        return _back(order_id)
    try:
        await api.post(f"/admin/orders/{order_id}/extend", auth=True, json=body)
        session.flash("Срок заказа продлён.", "success")
    except ApiError as exc:
        if exc.status not in (404, 409, 422):
            raise
        session.flash(exc.detail, "error")
    return _back(order_id)


@router.post("/{order_id}/confirm-payment")
async def confirm_payment(
    request: Request, api: ApiDep, _staff: StaffDep, order_id: uuid.UUID
) -> Response:
    session = request.state.session
    try:
        await api.post(f"/admin/orders/{order_id}/confirm-payment", auth=True)
        session.flash("Оплата подтверждена, заказ оплачен.", "success")
    except ApiError as exc:
        if exc.status not in (404, 409):
            raise
        session.flash(exc.detail, "error")
    return _back(order_id)
