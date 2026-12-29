"""Восстановление пароля: письмо со ссылкой, одно использование, час на смену.

В ссылке случайное число записи (nonce) и его подпись. В БД лежит только число, в событии тоже: ни копия базы, ни
сообщения брокера не дают сменить чужой пароль, потому что подпись без секрета сервиса не вычислить.
"""

import uuid
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import delete, func, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError
from app.core.events import EventSink
from app.core.ratelimit import RateLimiter
from app.core.security import hash_password, read_reset_token
from app.modules.users.models import PasswordReset, RefreshToken, User
from app.modules.users.repository import UserRepository

log = structlog.get_logger("users")


class PasswordResetService:
    def __init__(
        self, session: AsyncSession, settings: Settings, limiter: RateLimiter, events: EventSink
    ) -> None:
        self._session = session
        self._settings = settings
        self._limiter = limiter
        self._events = events

    async def request(self, email: str, client_ip: str) -> None:
        """Отправляет ссылку. Ответ одинаков для любого адреса: есть ли такой аккаунт, отсюда не узнать."""
        s = self._settings
        await self._limiter.check(f"reset:ip:{client_ip}", s.password_reset_ip_limit, 3600)
        # Лимиты по адресу считаются и для несуществующих: разница в ответах выдала бы аккаунт.
        await self._limiter.check(f"reset:minute:{email}", 1, s.email_code_pause_seconds)
        await self._limiter.check(f"reset:day:{email}", s.password_reset_daily_limit, 86_400)
        user = await UserRepository(self._session).get_by_email(email)
        if user is None or not user.is_active:
            return
        values = {
            "nonce": uuid.uuid4(),
            "expires_at": datetime.now(UTC) + timedelta(minutes=s.password_reset_ttl_minutes),
        }
        # Одна действующая ссылка на пользователя: новая отменяет прежнюю.
        await self._session.execute(
            insert(PasswordReset)
            .values(user_id=user.id, **values)
            .on_conflict_do_update(index_elements=[PasswordReset.user_id], set_=values)
        )
        await self._events.publish(
            "user.password_reset_requested",
            {"user_id": str(user.id), "nonce": str(values["nonce"])},
        )
        await self._session.commit()
        log.info("password_reset_requested", user_id=str(user.id))

    async def reset(self, token: str, password: str) -> None:
        """Меняет пароль и закрывает вход на всех устройствах."""
        nonce = read_reset_token(token, self._settings)
        password_hash = await hash_password(password)
        # Удаление и есть проверка: из двух одновременных запросов с одной ссылкой сработает один.
        user_id = nonce and await self._session.scalar(
            delete(PasswordReset)
            .where(PasswordReset.nonce == nonce, PasswordReset.expires_at > func.now())
            .returning(PasswordReset.user_id)
        )
        if not user_id:
            raise ConflictError("Ссылка устарела или уже использована. Запросите новую.")
        now = datetime.now(UTC)
        email = await self._session.scalar(
            update(User)
            .where(User.id == user_id)
            .values(
                password_hash=password_hash,
                # До целой секунды: в access-токене время выпуска тоже в секундах (см. get_current_user).
                password_changed_at=now.replace(microsecond=0),
                # Ссылка пришла на эту почту, значит, она принадлежит пользователю.
                email_verified_at=func.coalesce(User.email_verified_at, now),
            )
            .returning(User.email)
        )
        await self._session.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        await self._session.commit()
        await self._limiter.reset(f"login:email:{email}")  # неудачные попытки со старым паролем
        log.info("password_reset_done", user_id=str(user_id))
