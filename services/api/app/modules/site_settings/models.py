"""Настройки сайта, которые администратор меняет без выкатки: переключатели способов оплаты и т. п."""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class SiteSetting(Base):
    """Одна настройка «ключ → да/нет». Допустимые ключи и их начальные значения описаны в коде (registry.py), а в
    таблице лежат только значения, которые админ уже менял (и строки, созданные миграцией)."""

    __tablename__ = "site_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[bool] = mapped_column(Boolean)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    # Кто последним менял. Пустеет, если пользователя удалили: сама настройка от этого не страдает.
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )


class SiteText(Base):
    """Текстовые данные сайта (название, телефон, почта, адрес, часы работы, реквизиты владельца). Одна строка на
    поле; если строки нет, действует значение по умолчанию из registry.py."""

    __tablename__ = "site_texts"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
