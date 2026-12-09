from datetime import datetime

from pydantic import BaseModel


class PublicSettings(BaseModel):
    """Что нужно покупателю: какие способы оплаты сейчас доступны."""

    online_payment_enabled: bool
    cash_payment_enabled: bool


class SettingOut(BaseModel):
    key: str
    title: str
    description: str
    value: bool
    updated_at: datetime | None  # пусто, пока настройку никто не менял
    updated_by_email: str | None


class SettingUpdate(BaseModel):
    value: bool
