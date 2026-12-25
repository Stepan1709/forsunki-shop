"""База знаний по технике: какие двигатели стояли на модели и какие детали топливной системы у двигателя.

Это справочник, а не товары: номер детали может быть здесь, даже если её нет в продаже. С товаром магазина деталь
сопоставляется по номеру без пробелов и дефисов (`part_normalized` = `injectors.oem_normalized`), отдельной связи нет:
заведённый позже товар подхватится сам. Двигатели лежат в общей таблице `engines` (catalog/models.py).

Данные загружает команда `app.cli import-vehicles` (см. importer.py). У каждой строки есть источник и уверенность:
`low` покупателю не показывается, пока администратор её не подтвердит (см. `shown`).
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ColumnElement,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    or_,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class Confidence(enum.StrEnum):
    HIGH = "high"  # официальный каталог или два независимых источника
    MEDIUM = "medium"  # один внятный источник
    LOW = "low"  # источники спорят или указание косвенное


class VehicleKind(enum.StrEnum):
    PASSENGER = "passenger"
    LIGHT_COMMERCIAL = "light_commercial"
    TRUCK = "truck"
    BUS = "bus"
    CONSTRUCTION = "construction"
    AGRICULTURAL = "agricultural"


class PartKind(enum.StrEnum):
    INJECTOR = "injector"
    HIGH_PRESSURE_PUMP = "high_pressure_pump"
    UNIT_PUMP = "unit_pump"  # секция индивидуального насоса (PLD)
    NOZZLE = "nozzle"
    CONTROL_VALVE = "control_valve"
    OTHER = "other"


class Review(enum.StrEnum):
    """Решение администратора. Оно важнее уверенности из файла, и повторная загрузка его не меняет."""

    CONFIRMED = "confirmed"  # показывать, даже если источники спорят
    HIDDEN = "hidden"  # не показывать, даже если уверенность высокая


def _one_of(column: str, values: type[enum.StrEnum]) -> str:
    # Строка с CHECK вместо типа ENUM: новое значение добавляется обычной миграцией внутри транзакции.
    return f"{column} IN ({', '.join(repr(v.value) for v in values)})"


class ReviewMixin:
    """Колонки решения администратора: общие для деталей двигателя и двигателей модели."""

    review: Mapped[str | None] = mapped_column(String(10), default=None)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )


class VehicleModel(Base):
    """Модель техники; у автомобилей строка это одно поколение (Sprinter W906, 2006-2018)."""

    __tablename__ = "vehicle_models"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Стабильный ключ из файла данных: по нему повторная загрузка находит строку, даже если название поправили.
    key: Mapped[str] = mapped_column(String(100), unique=True)
    make: Mapped[str] = mapped_column(String(60))
    model: Mapped[str] = mapped_column(String(60))
    generation: Mapped[str | None] = mapped_column(String(60), default=None)
    body_code: Mapped[str | None] = mapped_column(String(60), default=None)
    year_from: Mapped[int | None] = mapped_column(Integer, default=None)
    year_to: Mapped[int | None] = mapped_column(
        Integer, default=None
    )  # пусто: выпускается или неизвестно
    category: Mapped[str] = mapped_column(String(20))
    source_url: Mapped[str] = mapped_column(String(500))

    __table_args__ = (
        CheckConstraint(_one_of("category", VehicleKind), name="category_known"),
        # Выбор «марка -> модель»: список моделей марки по порядку.
        Index("ix_vehicle_models_make_model", "make", "model"),
    )


class VehicleModelEngine(ReviewMixin, Base):
    """Двигатель, который ставили на модель. Одна пара может повторяться с разными модификациями (TGS 26.360, 33.360)."""

    __tablename__ = "vehicle_model_engines"

    id: Mapped[int] = mapped_column(primary_key=True)
    vehicle_model_id: Mapped[int] = mapped_column(
        ForeignKey("vehicle_models.id", ondelete="CASCADE")
    )
    engine_id: Mapped[int] = mapped_column(ForeignKey("engines.id", ondelete="CASCADE"))
    # Входят в уникальный ключ, поэтому пустая строка, а не NULL (NULL в UNIQUE не равны друг другу).
    trade_name: Mapped[str] = mapped_column(String(60), default="", server_default="")
    power_hp: Mapped[str] = mapped_column(String(60), default="", server_default="")
    year_from: Mapped[int | None] = mapped_column(Integer, default=None)
    year_to: Mapped[int | None] = mapped_column(Integer, default=None)
    confidence: Mapped[str] = mapped_column(String(10))
    source_url: Mapped[str] = mapped_column(String(500))
    note: Mapped[str | None] = mapped_column(String(500), default=None)

    __table_args__ = (
        UniqueConstraint(
            "vehicle_model_id",
            "engine_id",
            "trade_name",
            "power_hp",
            name="uq_vehicle_model_engines_variant",
        ),
        CheckConstraint(_one_of("confidence", Confidence), name="confidence_known"),
        CheckConstraint(_one_of("review", Review), name="review_known"),
        Index("ix_vehicle_model_engines_engine_id", "engine_id"),
    )


class EnginePart(ReviewMixin, Base):
    """Деталь топливной системы, которая подходит к двигателю."""

    __tablename__ = "engine_parts"

    id: Mapped[int] = mapped_column(primary_key=True)
    engine_id: Mapped[int] = mapped_column(ForeignKey("engines.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))
    manufacturer: Mapped[str] = mapped_column(String(60))
    part_number: Mapped[str] = mapped_column(String(64))
    part_normalized: Mapped[str] = mapped_column(String(64))
    actuator: Mapped[str | None] = mapped_column(String(20), default=None)
    fits_note: Mapped[str | None] = mapped_column(
        String(300), default=None
    )  # «до 05.2010», «170 л.с.»
    is_original: Mapped[bool] = mapped_column(Boolean)
    replaced_by: Mapped[str | None] = mapped_column(String(64), default=None)
    # Для распылителя и клапана номер форсунки; у форсунки это основной номер, если записан второй её номер.
    parent_part_number: Mapped[str | None] = mapped_column(String(64), default=None)
    confidence: Mapped[str] = mapped_column(String(10))
    source_url: Mapped[str] = mapped_column(String(500))
    source_url_2: Mapped[str | None] = mapped_column(String(500), default=None)
    note: Mapped[str | None] = mapped_column(String(500), default=None)

    __table_args__ = (
        UniqueConstraint("engine_id", "part_normalized", name="uq_engine_parts_engine_part"),
        CheckConstraint(_one_of("kind", PartKind), name="kind_known"),
        CheckConstraint(_one_of("confidence", Confidence), name="confidence_known"),
        CheckConstraint(_one_of("review", Review), name="review_known"),
        Index("ix_engine_parts_part_normalized", "part_normalized"),
    )


class PartCrossNumber(Base):
    """Номер автопроизводителя для той же детали: Bosch 0445110183 и, например, VAG 03L130277B."""

    __tablename__ = "part_cross_numbers"

    id: Mapped[int] = mapped_column(primary_key=True)
    manufacturer: Mapped[str] = mapped_column(String(60))
    part_number: Mapped[str] = mapped_column(String(64))
    part_normalized: Mapped[str] = mapped_column(String(64))
    oe_brand: Mapped[str] = mapped_column(String(60))
    oe_number: Mapped[str] = mapped_column(String(64))
    oe_normalized: Mapped[str] = mapped_column(String(64))
    confidence: Mapped[str] = mapped_column(String(10))
    source_url: Mapped[str] = mapped_column(String(500))

    __table_args__ = (
        UniqueConstraint(
            "part_normalized", "oe_brand", "oe_normalized", name="uq_part_cross_numbers_pair"
        ),
        CheckConstraint(_one_of("confidence", Confidence), name="confidence_known"),
        Index("ix_part_cross_numbers_oe_normalized", "oe_normalized"),
    )


def shown(row: type[EnginePart] | type[VehicleModelEngine]) -> ColumnElement[bool]:
    """Условие «строку видит покупатель»: подтверждена, а без решения администратора уверенность не низкая."""
    return or_(
        row.review == Review.CONFIRMED,
        row.review.is_(None) & (row.confidence != Confidence.LOW),
    )
