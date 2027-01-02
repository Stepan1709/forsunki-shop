import uuid
from datetime import datetime
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StrictBool,
    field_validator,
)

from app.core.consent import require_consent
from app.core.phone import check_phone
from app.modules.users.models import UserRole


def _normalize_email(value: str) -> str:
    # Регистр локальной части на практике не различают; приводим, чтобы не плодить дубли.
    return value.strip().lower()


NormalizedEmail = Annotated[EmailStr, AfterValidator(_normalize_email)]


class RegisterRequest(BaseModel):
    email: NormalizedEmail
    # Верхний предел защищает от огромных «паролей», на хэширование которых уходил бы CPU.
    password: str = Field(min_length=8, max_length=128)
    # Явное согласие на обработку персональных данных: без него регистрация не проходит.
    consent: StrictBool  # обязательное поле: только настоящее true (не строка и не число)

    _consent_given = field_validator("consent")(require_consent)


class EmailCodeIn(BaseModel):
    code: str = Field(pattern=r"^[0-9]{4}$", description="4 цифры из письма")


class EmailChangeIn(BaseModel):
    email: NormalizedEmail


class PasswordForgotIn(BaseModel):
    email: NormalizedEmail


class PasswordResetIn(BaseModel):
    token: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=8, max_length=128)  # как при регистрации


class LoginRequest(BaseModel):
    email: NormalizedEmail
    # Минимальную длину при входе не проверяем: ответ не должен раскрывать правила пароля.
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=1, max_length=256)


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"  # noqa: S105  (тип схемы авторизации, не секрет)
    expires_in: int  # срок жизни access-токена, секунды


class ProfileIn(BaseModel):
    """Меняются только присланные поля; пустое значение очищает поле."""

    name: str | None = Field(default=None, min_length=2, max_length=100)
    phone: str | None = Field(default=None, max_length=32)

    @field_validator("name", "phone", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        return (value.strip() or None) if isinstance(value, str) else value

    _phone_format = field_validator("phone")(check_phone)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    role: UserRole
    email_verified: bool
    name: str | None
    phone: str | None
    created_at: datetime
