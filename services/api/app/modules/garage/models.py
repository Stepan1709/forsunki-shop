import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.modules.catalog.models import Engine


class UserVehicle(Base):
    """Автомобиль пользователя («Мои автомобили»): марка, модель и необязательный двигатель.

    Двигатель двух видов. Из справочника (`engine_id`): по нему подбираются товары, потому что у товаров применимость
    хранится связью с теми же двигателями. Текстом (`engine_text`): пользователь не нашёл свой двигатель в справочнике;
    подбор по нему не работает, но запись сохраняется. Одновременно задан максимум один из двух вариантов.
    Год выпуска и VIN намеренно не хранятся.
    """

    __tablename__ = "user_vehicles"

    id: Mapped[int] = mapped_column(primary_key=True)
    # CASCADE: автомобили принадлежат пользователю и удаляются вместе с ним.
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # Марка и модель всегда текстом: запись читается, даже если модель убрали из справочника.
    make: Mapped[str] = mapped_column(String(60))
    model: Mapped[str] = mapped_column(String(60))
    # Модель из базы знаний по технике; пусто, если покупатель вписал свою.
    vehicle_model_id: Mapped[int | None] = mapped_column(
        ForeignKey("vehicle_models.id", ondelete="SET NULL"), default=None
    )
    # SET NULL: если двигатель удалят из справочника, автомобиль остаётся (без подбора).
    engine_id: Mapped[int | None] = mapped_column(
        ForeignKey("engines.id", ondelete="SET NULL"), default=None
    )
    engine_text: Mapped[str | None] = mapped_column(String(100), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    engine: Mapped[Engine | None] = relationship(lazy="joined")

    __table_args__ = (
        CheckConstraint("engine_id IS NULL OR engine_text IS NULL", name="engine_id_or_text"),
        Index("ix_user_vehicles_user_created", "user_id", "created_at", "id"),
    )
