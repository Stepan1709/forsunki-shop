import re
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

_PHONE = re.compile(r"[0-9+()\- ]{6,32}")


class RepairRequestIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    phone: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = None
    vehicle: str = Field(min_length=2, max_length=200, description="Марка, модель, двигатель")
    injector: str | None = Field(
        default=None, max_length=200, description="Артикул или производитель форсунки"
    )
    description: str = Field(min_length=10, max_length=2000)
    # Поле-ловушка для ботов: в форме оно скрыто от людей, а бот заполняет все поля подряд.
    website: str = Field(default="", max_length=200)
    # Явное согласие на обработку персональных данных (без него заявка не принимается).
    consent: StrictBool  # обязательное поле: только настоящее true (не строка и не число)

    _consent_given = field_validator("consent")(require_consent)

    @field_validator("name", "vehicle", "description", "injector", "phone", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @field_validator("phone")
    @classmethod
    def _phone_format(cls, value: str | None) -> str | None:
        if value is not None and not _PHONE.fullmatch(value):
            raise ValueError("Телефон: цифры, пробелы, +, -, скобки; от 6 символов")
        return value

    @model_validator(mode="after")
    def _has_contact(self) -> Self:
        if not self.phone and not self.email:
            raise ValueError("Укажите телефон или email, чтобы мы могли связаться с вами")
        return self


class RepairRequestOut(BaseModel):
    id: uuid.UUID
    status: str


class PartRequestIn(BaseModel):
    """Заявка на товар, которого нет в наличии (или который нужно дозаказать)."""

    name: str = Field(min_length=2, max_length=100)
    phone: str | None = Field(default=None, max_length=32)
    email: EmailStr | None = None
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
    website: str = Field(default="", max_length=200)  # поле-ловушка для ботов
    consent: StrictBool  # обязательное поле: только настоящее true (не строка и не число)

    _consent_given = field_validator("consent")(require_consent)

    @field_validator(
        "name",
        "phone",
        "part_article",
        "part_manufacturer",
        "part_name",
        "vehicle",
        "comment",
        mode="before",
    )
    @classmethod
    def _strip(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @field_validator("phone")
    @classmethod
    def _phone_format(cls, value: str | None) -> str | None:
        if value is not None and not _PHONE.fullmatch(value):
            raise ValueError("Телефон: цифры, пробелы, +, -, скобки; от 6 символов")
        return value

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if not self.phone and not self.email:
            raise ValueError("Укажите телефон или email, чтобы мы могли связаться с вами")
        if not (self.part_article or self.part_manufacturer or self.part_name):
            raise ValueError("Укажите артикул, производителя или название товара")
        return self
