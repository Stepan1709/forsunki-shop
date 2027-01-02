import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Index, String, func, true
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


class UserRole(enum.StrEnum):
    CUSTOMER = "customer"
    ADMIN = "admin"
    # Мастер ремонта: работает с клиентами и ремонтами (раздел «Клиенты»), но не с товарами, текстами и статистикой.
    MASTER = "master"


class User(Base):
    __tablename__ = "users"

    # UUID вместо серийного числа: идентификатор нельзя перебрать (дополнительная защита от IDOR).
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # Хранится в нижнем регистре (приводится в схеме), поэтому обычного UNIQUE достаточно
    # и регистр не позволит завести дубль. Уникальность гарантирует БД, а не проверка в коде.
    email: Mapped[str] = mapped_column(String(320), unique=True)
    # Контакты для заявок, по желанию. Телефон не подтверждён: по нему можно подсказать, но нельзя ничего доверить.
    name: Mapped[str | None] = mapped_column(String(100), default=None)
    phone: Mapped[str | None] = mapped_column(String(32), default=None)  # как ввели
    phone_normalized: Mapped[str | None] = mapped_column(String(16), default=None)  # для поиска
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[UserRole] = mapped_column(
        Enum(UserRole, name="user_role", values_callable=lambda e: [m.value for m in e]),
        default=UserRole.CUSTOMER,
    )
    is_active: Mapped[bool] = mapped_column(default=True, server_default=true())
    # Согласие на обработку персональных данных при регистрации (см. core/consent.py). Пусто у аккаунтов, созданных
    # администратором (команда create-user) и до появления согласия.
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    consent_version: Mapped[str | None] = mapped_column(String(20), default=None)
    # Когда подтвердили почту кодом. Пусто: заказ оформить нельзя, а через несколько дней аккаунт без заказов удаляется
    # (worker/retention.py). У созданных администратором заполнено сразу.
    email_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    # Последнее восстановление пароля: access-токены, выданные раньше, больше не действуют.
    password_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index(
            "ix_users_unverified_created",
            "created_at",
            postgresql_where="email_verified_at IS NULL",
        ),
    )

    @property
    def email_verified(self) -> bool:
        return self.email_verified_at is not None


class EmailCode(Base):
    """Текущий код подтверждения почты: у пользователя он один, новый заменяет прежний. Самого кода здесь нет."""

    __tablename__ = "email_codes"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    nonce: Mapped[uuid.UUID] = mapped_column()
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PasswordReset(Base):
    """Действующая ссылка восстановления пароля (одна на пользователя). Самого ключа здесь нет."""

    __tablename__ = "password_resets"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    nonce: Mapped[uuid.UUID] = mapped_column(unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RefreshToken(Base):
    """Refresh-токен. Токены одной цепочки входа (после ротаций) образуют семью (family_id)."""

    __tablename__ = "refresh_tokens"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    family_id: Mapped[uuid.UUID] = mapped_column(index=True)
    # Только SHA-256 токена: утечка БД не даёт готовых токенов.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
