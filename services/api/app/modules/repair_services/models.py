"""Услуги ремонта и их цены: таблица на странице «Ремонт». Администратор правит её без выкатки новой версии."""

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class RepairService(Base):
    __tablename__ = "repair_services"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    # Цена свободным текстом: «от 1 500 ₽», «1 200-2 000 ₽», «по договорённости».
    price: Mapped[str] = mapped_column(String(100))
    # Порядок показа по возрастанию. Новая услуга получает максимум + 1; перемещение меняет позиции местами.
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
