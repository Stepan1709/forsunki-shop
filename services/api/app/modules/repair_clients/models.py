"""Клиенты на ремонт и история их ремонтов.

Заявки с сайта видны только в письме мастеру, а клиенты, позвонившие по визитке, нигде не учитываются. Эти таблицы
дают единое место: клиент (по телефону или почте) и его ремонты. Заявка из таблицы repair_requests не меняется:
на неё ссылается ремонт, а её статус меняет только этот модуль (условным UPDATE).
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


def _enum(enum_cls: type[enum.StrEnum], name: str) -> Enum:
    return Enum(enum_cls, name=name, values_callable=lambda e: [m.value for m in e])


class RepairClientSource(enum.StrEnum):
    SITE_REQUEST = "site_request"  # появился из заявки с сайта
    MANUAL = "manual"  # добавлен вручную (позвонил по визитке и т.п.)


class RepairJobStatus(enum.StrEnum):
    IN_PROGRESS = "IN_PROGRESS"
    DONE = "DONE"
    CANCELLED = "CANCELLED"


class RepairCancelReason(enum.StrEnum):
    CLIENT_DECLINED = "client_declined"  # клиент передумал
    NOT_REPAIRABLE = "not_repairable"  # ремонт невозможен
    OTHER = "other"


class RepairClient(Base):
    __tablename__ = "repair_clients"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100))
    phone: Mapped[str | None] = mapped_column(String(32), default=None)  # как ввели
    # Телефон для сравнения (см. normalize_phone): по нему ищут клиента и на нём стоит уникальность.
    phone_normalized: Mapped[str | None] = mapped_column(String(16), default=None)
    email: Mapped[str | None] = mapped_column(String(254), default=None)  # в нижнем регистре
    source: Mapped[RepairClientSource] = mapped_column(
        _enum(RepairClientSource, "repair_client_source")
    )
    source_note: Mapped[str | None] = mapped_column(
        String(100), default=None
    )  # «визитка», «звонок»
    # Аккаунт на сайте: подставляется автоматически, если почта клиента совпала с почтой пользователя.
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    comment: Mapped[str | None] = mapped_column(Text, default=None)  # заметки администратора
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        # Один телефон это один клиент (в любом написании); у клиентов без телефона уникальность не требуется.
        Index(
            "uq_repair_clients_phone_normalized",
            "phone_normalized",
            unique=True,
            postgresql_where=text("phone_normalized IS NOT NULL"),
        ),
        Index("ix_repair_clients_email_lower", text("lower(email)")),
        CheckConstraint("phone_normalized IS NOT NULL OR email IS NOT NULL", name="has_contact"),
    )


class RepairJob(Base):
    """Один ремонт: история клиента. Платная диагностика это CANCELLED с причиной и суммой, а не отдельный статус."""

    __tablename__ = "repair_jobs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # RESTRICT: клиента с историей ремонтов удалить нельзя.
    client_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repair_clients.id", ondelete="RESTRICT")
    )
    # Связь с заявкой. UNIQUE: из одной заявки получается не больше одного ремонта (защита от двойного приёма).
    repair_request_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("repair_requests.id", ondelete="SET NULL"), unique=True, default=None
    )
    status: Mapped[RepairJobStatus] = mapped_column(
        _enum(RepairJobStatus, "repair_job_status"), default=RepairJobStatus.IN_PROGRESS
    )
    vehicle: Mapped[str] = mapped_column(String(200))  # автомобиль и двигатель
    injector: Mapped[str | None] = mapped_column(
        String(200), default=None
    )  # артикул или производитель
    problem: Mapped[str] = mapped_column(Text)  # со слов клиента
    works_description: Mapped[str | None] = mapped_column(Text, default=None)  # что сделали
    # Деньги целыми копейками. У отменённого ремонта это сумма платной диагностики.
    price_kopecks: Mapped[int | None] = mapped_column(Integer, default=None)
    cancel_reason: Mapped[RepairCancelReason | None] = mapped_column(
        _enum(RepairCancelReason, "repair_cancel_reason"), default=None
    )
    cancel_comment: Mapped[str | None] = mapped_column(Text, default=None)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    __table_args__ = (
        CheckConstraint("price_kopecks IS NULL OR price_kopecks >= 0", name="price_non_negative"),
        # Причина отмены есть тогда и только тогда, когда ремонт отменён.
        CheckConstraint(
            "(status = 'CANCELLED') = (cancel_reason IS NOT NULL)",
            name="cancel_reason_iff_cancelled",
        ),
        Index("ix_repair_jobs_client_created", "client_id", text("created_at DESC")),
    )
