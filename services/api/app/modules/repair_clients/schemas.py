import uuid
from datetime import datetime
from typing import Self

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

from app.core.phone import check_phone
from app.modules.repair_clients.models import (
    RepairCancelReason,
    RepairClientSource,
    RepairJobStatus,
)


def _blank_to_none(value: object) -> object:
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


# ----------------------------------------------------------------------------------- ремонты
class JobOut(BaseModel):
    id: uuid.UUID
    client_id: uuid.UUID
    repair_request_id: uuid.UUID | None
    status: RepairJobStatus
    vehicle: str
    injector: str | None
    problem: str
    works_description: str | None
    price_kopecks: int | None
    cancel_reason: RepairCancelReason | None
    cancel_comment: str | None
    created_at: datetime
    updated_at: datetime
    closed_at: datetime | None


class JobUpdate(BaseModel):
    """Правка описания работ и проблемы (сумма здесь не меняется: её задаёт только администратор)."""

    works_description: str | None = Field(default=None, max_length=5000)  # присланный null очищает
    problem: str | None = Field(default=None, min_length=3, max_length=2000)

    @field_validator("works_description", "problem", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        return _blank_to_none(value)


class JobCancel(BaseModel):
    reason: RepairCancelReason
    comment: str | None = Field(default=None, max_length=1000)

    @field_validator("comment", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        return _blank_to_none(value)


class JobPrice(BaseModel):
    # Копейки целым числом; потолок защищает от опечатки в лишних нулях (1 000 000 ₽).
    price_kopecks: int = Field(ge=0, le=100_000_000)


class LastJob(BaseModel):
    id: uuid.UUID
    vehicle: str
    status: RepairJobStatus
    created_at: datetime


class JobCreate(BaseModel):
    vehicle: str = Field(min_length=2, max_length=200, description="Автомобиль и двигатель")
    injector: str | None = Field(default=None, max_length=200)
    problem: str = Field(min_length=3, max_length=2000)

    @field_validator("vehicle", "injector", "problem", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        return _blank_to_none(value)


# ----------------------------------------------------------------------------------- клиенты
class ClientItem(BaseModel):
    id: uuid.UUID
    name: str
    phone: str | None
    email: str | None
    source: RepairClientSource
    source_note: str | None
    has_account: bool  # почта совпала с аккаунтом на сайте
    jobs_count: int
    last_job: LastJob | None
    created_at: datetime


class ClientCard(ClientItem):
    comment: str | None
    account_email: str | None
    jobs: list[JobOut]  # история ремонтов, новые сверху


class ClientPage(BaseModel):
    items: list[ClientItem]
    next_cursor: str | None = None


class ClientCreate(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    phone: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = None
    source_note: str | None = Field(default=None, max_length=100)
    comment: str | None = Field(default=None, max_length=2000)

    @field_validator("name", "phone", "source_note", "comment", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        return _blank_to_none(value)

    @field_validator("phone")
    @classmethod
    def _phone_format(cls, value: str | None) -> str | None:
        return check_phone(value)

    @model_validator(mode="after")
    def _has_contact(self) -> Self:
        if not self.phone and not self.email:
            raise ValueError("Укажите телефон или email клиента")
        return self


class ClientUpdate(BaseModel):
    """Правка контактов и заметок: меняются только присланные поля; присланный null очищает необязательное поле."""

    name: str | None = Field(default=None, min_length=2, max_length=100)
    phone: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = None
    source_note: str | None = Field(default=None, max_length=100)
    comment: str | None = Field(default=None, max_length=2000)

    @field_validator("name", "phone", "source_note", "comment", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        return _blank_to_none(value)

    @field_validator("phone")
    @classmethod
    def _phone_format(cls, value: str | None) -> str | None:
        return check_phone(value)


# ----------------------------------------------------------------------------------- заявки
class RequestItem(BaseModel):
    id: uuid.UUID
    status: str
    name: str
    phone: str | None
    email: str | None
    kind: str  # repair или part
    vehicle: str | None
    injector: str | None
    description: str | None
    quantity: int | None  # заявка на товар
    injector_id: int | None  # товар, с карточки которого оставили заявку
    part_article: str | None
    part_manufacturer: str | None
    part_name: str | None
    created_at: datetime
    by_staff: bool  # создал сотрудник (клиент позвонил), а не посетитель сайта
    job_id: uuid.UUID | None  # ремонт по этой заявке, если она уже принята
    client_id: uuid.UUID | None


class RequestPage(BaseModel):
    items: list[RequestItem]
    next_cursor: str | None = None


class AcceptIn(BaseModel):
    """Необязательные правки данных при приёме заявки (приоритет у правок)."""

    name: str | None = Field(default=None, min_length=2, max_length=100)
    phone: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = None
    vehicle: str | None = Field(default=None, min_length=2, max_length=200)
    injector: str | None = Field(default=None, max_length=200)
    problem: str | None = Field(default=None, min_length=3, max_length=2000)

    @field_validator("name", "phone", "vehicle", "injector", "problem", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        return _blank_to_none(value)

    @field_validator("phone")
    @classmethod
    def _phone_format(cls, value: str | None) -> str | None:
        return check_phone(value)


class AcceptOut(BaseModel):
    client: ClientItem
    job: JobOut


# ----------------------------------------------------------------------------------- аккаунты и поиск
class AccountItem(BaseModel):
    id: uuid.UUID
    email: str
    name: str | None
    phone: str | None
    created_at: datetime
    is_active: bool


class AccountPage(BaseModel):
    items: list[AccountItem]
    next_cursor: str | None = None


class SearchOut(BaseModel):
    clients: list[ClientItem]
    requests: list[RequestItem]  # заявки с сайта, ещё не принятые
    accounts: list[AccountItem]


class ContactOut(BaseModel):
    """Известный человек для формы заявки: клиент на ремонт, аккаунт сайта или то и другое."""

    id: uuid.UUID  # клиента, а если его нет, аккаунта
    name: str | None
    phone: str | None
    email: str | None
    has_account: bool
    vehicles: list[str]  # автомобили из профиля и прошлых ремонтов
