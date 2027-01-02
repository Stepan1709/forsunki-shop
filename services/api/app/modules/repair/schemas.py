import uuid
from typing import Self

from pydantic import (
    BaseModel,
    EmailStr,
    Field,
    StrictBool,
    field_validator,
    model_validator,
)

from app.core.consent import require_consent
from app.core.phone import check_phone


def _blank_to_none(value: object) -> object:
    return (value.strip() or None) if isinstance(value, str) else value


class _Contacts(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    phone: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = None

    _strip_contacts = field_validator("name", "phone", mode="before")(_blank_to_none)
    _phone_format = field_validator("phone")(check_phone)

    @model_validator(mode="after")
    def _has_contact(self) -> Self:
        if not self.phone and not self.email:
            raise ValueError("Укажите телефон или email, чтобы мы могли связаться с вами")
        return self


class RepairData(_Contacts):
    """Заявка на ремонт. В таком виде её записывает сотрудник со слов клиента."""

    vehicle: str = Field(min_length=2, max_length=200, description="Марка, модель, двигатель")
    injector: str | None = Field(
        default=None, max_length=200, description="Артикул или производитель форсунки"
    )
    description: str = Field(min_length=3, max_length=2000)

    _strip_repair = field_validator("vehicle", "description", "injector", mode="before")(
        _blank_to_none
    )


class PartData(_Contacts):
    """Заявка на товар, которого нет в наличии (или который нужно дозаказать)."""

    injector_id: int | None = Field(
        default=None, ge=1, description="Товар, с карточки которого оставили заявку"
    )
    part_article: str | None = Field(default=None, max_length=100)
    part_manufacturer: str | None = Field(default=None, max_length=100)
    part_name: str | None = Field(default=None, max_length=200)
    quantity: int = Field(ge=1, le=999)
    vehicle: str | None = Field(
        default=None, max_length=200, description="Марка, модель, двигатель"
    )
    comment: str | None = Field(default=None, max_length=2000)

    _strip_part = field_validator(
        "part_article", "part_manufacturer", "part_name", "vehicle", "comment", mode="before"
    )(_blank_to_none)

    @model_validator(mode="after")
    def _has_part(self) -> Self:
        if not (self.part_article or self.part_manufacturer or self.part_name):
            raise ValueError("Укажите артикул, производителя или название товара")
        return self


class _FromSite(BaseModel):
    """Что требуется только от посетителя сайта."""

    # Поле-ловушка для ботов: в форме оно скрыто от людей, а бот заполняет все поля подряд.
    website: str = Field(default="", max_length=200)
    # Явное согласие на обработку персональных данных (без него заявка не принимается).
    consent: StrictBool  # обязательное поле: только настоящее true (не строка и не число)

    _consent_given = field_validator("consent")(require_consent)


class RepairRequestIn(RepairData, _FromSite):
    description: str = Field(min_length=10, max_length=2000)


class PartRequestIn(PartData, _FromSite):
    pass


class RepairRequestOut(BaseModel):
    id: uuid.UUID
    status: str
