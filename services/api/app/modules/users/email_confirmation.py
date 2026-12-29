"""Подтверждение почты кодом из 4 цифр.

Сам код нигде не хранится и не передаётся через брокер: он вычисляется из случайного числа записи (nonce) и секрета
сервиса. Поэтому воркер при повторе отправит тот же код, а в БД, очередях и логах его нет.

Четырёх цифр хватает из-за ограничений: 5 попыток на код и не больше 10 кодов в сутки на аккаунт.
"""

import hmac
import uuid
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError, ConflictError
from app.core.events import EventSink
from app.core.ratelimit import RateLimiter
from app.core.security import email_code
from app.modules.users.models import EmailCode, User

log = structlog.get_logger("users")

_EXPIRED = "Код устарел или попытки закончились. Запросите новый."


async def new_code(session: AsyncSession, settings: Settings, user_id: uuid.UUID) -> uuid.UUID:
    """Заменяет код пользователя новым (прежний больше не подойдёт). Commit делает вызывающий."""
    values = {
        "nonce": uuid.uuid4(),
        "attempts": 0,
        "expires_at": datetime.now(UTC) + timedelta(minutes=settings.email_code_ttl_minutes),
    }
    await session.execute(
        insert(EmailCode)
        .values(user_id=user_id, **values)
        .on_conflict_do_update(index_elements=[EmailCode.user_id], set_=values)
    )
    return uuid.UUID(str(values["nonce"]))


class EmailConfirmation:
    def __init__(
        self, session: AsyncSession, settings: Settings, limiter: RateLimiter, events: EventSink
    ) -> None:
        self._session = session
        self._settings = settings
        self._limiter = limiter
        self._events = events

    async def verify(self, user: User, code: str) -> None:
        """Проверяет код. Повтор после успеха не ошибка."""
        if user.email_verified:
            return
        # Попытка засчитывается до сравнения и сразу фиксируется: параллельные запросы не дадут лишних попыток.
        row = (
            await self._session.execute(
                update(EmailCode)
                .where(
                    EmailCode.user_id == user.id,
                    EmailCode.attempts < self._settings.email_code_attempts,
                    EmailCode.expires_at > func.now(),
                )
                .values(attempts=EmailCode.attempts + 1)
                .returning(EmailCode.nonce, EmailCode.attempts)
            )
        ).one_or_none()
        await self._session.commit()
        if row is None:
            raise ConflictError(_EXPIRED)
        if not hmac.compare_digest(email_code(row.nonce, self._settings), code):
            left = self._settings.email_code_attempts - row.attempts
            if left <= 0:
                raise ConflictError(_EXPIRED)
            raise AppError(f"Неверный код. Осталось попыток: {left}", status_code=422)
        # Условие на nonce: пока шла проверка, почту могли сменить, и код относился к прежней.
        confirmed = await self._session.execute(
            update(User)
            .where(
                User.id == user.id,
                select(EmailCode.user_id)
                .where(EmailCode.user_id == user.id, EmailCode.nonce == row.nonce)
                .exists(),
            )
            .values(email_verified_at=func.now())
            .returning(User.id)
        )
        await self._session.commit()
        if confirmed.first() is None:
            raise ConflictError(_EXPIRED)
        log.info("email_confirmed", user_id=str(user.id))

    async def resend(self, user: User) -> None:
        if user.email_verified:
            raise ConflictError("Почта уже подтверждена")
        await self._check_limits(user)
        await self._send(user)

    async def change_email(self, user: User, email: str) -> None:
        """Исправить опечатку можно только до подтверждения."""
        if user.email_verified:
            raise ConflictError("Почта уже подтверждена")
        await self._check_limits(user)
        user.email = email
        try:
            await self._session.flush()
        except IntegrityError:
            await self._session.rollback()
            raise ConflictError("Пользователь с таким email уже существует") from None
        await self._send(user)
        log.info("unconfirmed_email_changed", user_id=str(user.id))

    async def _send(self, user: User) -> None:
        nonce = await new_code(self._session, self._settings, user.id)
        await self._events.publish(
            "user.email_code_requested", {"user_id": str(user.id), "nonce": str(nonce)}
        )
        await self._session.commit()

    async def _check_limits(self, user: User) -> None:
        s = self._settings
        await self._limiter.check(f"email-code:minute:{user.id}", 1, s.email_code_pause_seconds)
        await self._limiter.check(f"email-code:day:{user.id}", s.email_code_daily_limit, 86_400)
