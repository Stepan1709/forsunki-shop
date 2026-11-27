import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

from app.modules.orders.state import OrderStatus, PaymentMethod


class OrderItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    injector_id: int
    oem_number: str
    title: str
    unit_price_kopecks: int  # цена на момент оформления (снимок), а не текущая цена каталога
    quantity: int

    @computed_field  # type: ignore[prop-decorator]
    @property
    def line_total_kopecks(self) -> int:
        return self.unit_price_kopecks * self.quantity


class CheckoutIn(BaseModel):
    """Тело POST /orders. Тело можно не присылать: тогда заказ онлайн, как раньше."""

    payment_method: PaymentMethod = PaymentMethod.ONLINE


class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: OrderStatus
    payment_method: PaymentMethod
    total_kopecks: int
    currency: str
    created_at: datetime
    expires_at: datetime
    paid_at: datetime | None
    items: list[OrderItemOut]


class OrderPage(BaseModel):
    items: list[OrderOut]
    next_cursor: str | None = None


class AdminOrderOut(OrderOut):
    """Заказ для администратора: плюс кто заказал и кто подтвердил оплату при получении."""

    user_id: uuid.UUID
    user_email: str
    confirmed_by_email: str | None = None


class AdminOrderPage(BaseModel):
    items: list[AdminOrderOut]
    next_cursor: str | None = None


class ExtendIn(BaseModel):
    """Продление срока заказа с оплатой при получении: либо на N дней от текущего срока, либо до даты."""

    add_days: int | None = Field(default=None, ge=1, le=365)
    until: datetime | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> "ExtendIn":
        if (self.add_days is None) == (self.until is None):
            raise ValueError("укажите либо add_days, либо until")
        return self
