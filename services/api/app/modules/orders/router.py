import uuid

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.deps import get_session, get_settings
from app.core.events import EventSink, get_event_sink
from app.core.idempotency import IdempotentResult, get_idempotency_key
from app.modules.orders.schemas import (
    AdminOrderOut,
    AdminOrderPage,
    CheckoutIn,
    ExtendIn,
    OrderOut,
    OrderPage,
)
from app.modules.orders.service import DEFAULT_LIMIT, MAX_LIMIT, OrderService
from app.modules.orders.state import OrderStatus, PaymentMethod
from app.modules.users.deps import get_current_user, require_staff, require_verified_email
from app.modules.users.models import User

router = APIRouter(prefix="/orders", tags=["orders"])


def get_order_service(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    events: EventSink = Depends(get_event_sink),
) -> OrderService:
    return OrderService(session, settings, events)


def _respond(result: IdempotentResult) -> JSONResponse:
    # Повтор запроса помечается заголовком, чтобы клиент (и тесты) отличали «создано сейчас» от «ответ из памяти».
    headers = {"Idempotent-Replayed": "true"} if result.replayed else {}
    return JSONResponse(result.body, status_code=result.status, headers=headers)


@router.post("", response_model=OrderOut, status_code=201)
async def create_order(
    payload: CheckoutIn | None = None,
    key: str = Depends(get_idempotency_key),
    user: User = Depends(require_verified_email),
    service: OrderService = Depends(get_order_service),
) -> JSONResponse:
    """Оформляет заказ из корзины. Заголовок Idempotency-Key обязателен: повтор вернёт тот же заказ.

    В теле можно выбрать способ оплаты (`online` или `cash`, при получении); без тела заказ онлайн."""
    method = payload.payment_method if payload else PaymentMethod.ONLINE
    return _respond(await service.checkout(user.id, key, method))


@router.get("", response_model=OrderPage)
async def list_orders(
    cursor: str | None = None,
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    user: User = Depends(get_current_user),
    service: OrderService = Depends(get_order_service),
) -> OrderPage:
    return await service.history(user.id, cursor, limit)


@router.get("/{order_id}", response_model=OrderOut)
async def get_order(
    order_id: uuid.UUID,
    user: User = Depends(get_current_user),
    service: OrderService = Depends(get_order_service),
) -> OrderOut:
    return await service.get(user.id, order_id)


@router.post("/{order_id}/cancel", response_model=OrderOut)
async def cancel_order(
    order_id: uuid.UUID,
    key: str = Depends(get_idempotency_key),
    user: User = Depends(get_current_user),
    service: OrderService = Depends(get_order_service),
) -> JSONResponse:
    return _respond(await service.cancel(user.id, order_id, key))


# ---------------------------------------------------------------------------------------- администратор
admin_router = APIRouter(
    prefix="/admin/orders", tags=["admin"], dependencies=[Depends(require_staff)]
)


@admin_router.get("", response_model=AdminOrderPage)
async def admin_list_orders(
    cursor: str | None = None,
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    status: OrderStatus | None = None,
    payment_method: PaymentMethod | None = None,
    service: OrderService = Depends(get_order_service),
) -> AdminOrderPage:
    return await service.admin_list(cursor, limit, status=status, method=payment_method)


@admin_router.get("/{order_id}", response_model=AdminOrderOut)
async def admin_get_order(
    order_id: uuid.UUID, service: OrderService = Depends(get_order_service)
) -> AdminOrderOut:
    return await service.admin_get(order_id)


@admin_router.post("/{order_id}/extend", response_model=AdminOrderOut)
async def extend_order(
    order_id: uuid.UUID,
    payload: ExtendIn,
    service: OrderService = Depends(get_order_service),
) -> AdminOrderOut:
    """Продлевает срок заказа с оплатой при получении (на N дней или до даты, не дальше предела из настроек)."""
    return await service.extend(order_id, payload)


@admin_router.post("/{order_id}/confirm-payment", response_model=AdminOrderOut)
async def confirm_cash_payment(
    order_id: uuid.UUID,
    staff: User = Depends(require_staff),
    service: OrderService = Depends(get_order_service),
) -> AdminOrderOut:
    """Подтверждает получение денег при передаче товара: заказ становится оплаченным (PAID)."""
    return await service.confirm_cash_payment(order_id, staff.id)
