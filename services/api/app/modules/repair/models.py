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
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class RepairStatus(enum.StrEnum):
    NEW = "NEW"  # заявка получена, мастер ещё не взял её в работу
    IN_PROGRESS = "IN_PROGRESS"
    DONE = "DONE"
    REJECTED = "REJECTED"


class RequestKind(enum.StrEnum):
    REPAIR = "repair"  # заявка на ремонт
    PART = "part"  # заявка на товар: нужной детали нет в наличии или её нужно дозаказать


class RepairRequest(Base):
    """Заявка на ремонт или на товар (`kind`). Подать её может и гость, поэтому связи с аккаунтом клиента нет.

    Заявки на товар лежат в той же таблице: у них общие идемпотентность, защита от ботов, лимиты, письма и список в
    админке. Название таблицы не меняем, чтобы не ломать ссылки на неё (ремонты, письма).
    """

    __tablename__ = "repair_requests"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # Ключ идемпотентности хранится прямо в заявке: у гостя нет user_id, по которому работает общая таблица
    # idempotency_keys. UNIQUE на ключ не даёт создать две заявки при повторе запроса.
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[RepairStatus] = mapped_column(
        Enum(RepairStatus, name="repair_status", values_callable=lambda e: [m.value for m in e]),
        default=RepairStatus.NEW,
    )
    kind: Mapped[RequestKind] = mapped_column(
        Enum(RequestKind, name="request_kind", values_callable=lambda e: [m.value for m in e]),
        default=RequestKind.REPAIR,
        server_default=RequestKind.REPAIR.value,
    )
    name: Mapped[str] = mapped_column(String(100))
    phone: Mapped[str | None] = mapped_column(String(32), default=None)
    email: Mapped[str | None] = mapped_column(String(254), default=None)
    # Марка, модель, двигатель. У ремонта обязательно, у заявки на товар нет (CHECK ниже).
    vehicle: Mapped[str | None] = mapped_column(String(200), default=None)
    injector: Mapped[str | None] = mapped_column(
        String(200), default=None
    )  # артикул или производитель
    # Что случилось (ремонт) или комментарий к заказу (товар).
    description: Mapped[str | None] = mapped_column(Text, default=None)
    quantity: Mapped[int | None] = mapped_column(Integer, default=None)  # только у заявки на товар
    # Товар, с карточки которого оставили заявку. Ссылка пустеет, если товар удалили, а копии полей ниже остаются:
    # заявка должна быть понятна, даже когда карточку поменяли или убрали.
    injector_id: Mapped[int | None] = mapped_column(
        ForeignKey("injectors.id", ondelete="SET NULL"), default=None
    )
    part_article: Mapped[str | None] = mapped_column(String(100), default=None)
    part_manufacturer: Mapped[str | None] = mapped_column(String(100), default=None)
    part_name: Mapped[str | None] = mapped_column(String(200), default=None)
    # Согласие на обработку персональных данных (см. core/consent.py); пусто у заявок до его появления.
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    consent_version: Mapped[str | None] = mapped_column(String(20), default=None)
    # Сотрудник, записавший заявку со слов клиента. Пусто: заявку оставили на сайте.
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "(kind = 'repair' AND vehicle IS NOT NULL AND description IS NOT NULL)"
            " OR (kind = 'part' AND quantity IS NOT NULL AND quantity > 0)",
            name="kind_fields",
        ),
        Index("ix_repair_requests_kind_created", "kind", "created_at"),
    )
