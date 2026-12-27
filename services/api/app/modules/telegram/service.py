"""Подключение сотрудников к ботам и список получателей.

Подключение: сотрудник нажимает кнопку в профиле и получает одноразовую ссылку на бота. Бот по коду из ссылки узнаёт
аккаунт, поэтому пароль от сайта в чат не вводится. В Redis лежит только хэш кода; код живёт десять минут.
"""

import hashlib
import json
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime

from redis.asyncio import Redis
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.modules.telegram.models import BOT_ROLES, TelegramBot, TelegramLink
from app.modules.users.models import User

LINK_TTL_SECONDS = 600
# Бот обновляет своё имя при каждом опросе Telegram. Имени нет: бот не настроен или не работает.
ONLINE_TTL_SECONDS = 180

OWNER_KEY = 0  # чат владельца из настроек сервера в журнале отправок


@dataclass(frozen=True)
class Chat:
    key: int  # под этим номером отправка отмечается в report_deliveries
    id: int


def _code_key(code: str) -> str:
    return f"telegram:link:{hashlib.sha256(code.encode()).hexdigest()}"


def _online_key(bot: TelegramBot) -> str:
    return f"telegram:online:{bot.value}"


class LinkCodes:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def issue(self, bot: TelegramBot, user_id: uuid.UUID) -> str:
        code = secrets.token_urlsafe(24)
        value = json.dumps({"bot": bot.value, "user_id": str(user_id)})
        await self._redis.set(_code_key(code), value, ex=LINK_TTL_SECONDS)
        return code

    async def consume(self, bot: TelegramBot, code: str) -> uuid.UUID | None:
        """Владелец кода или None. Код действует один раз и только для своего бота."""
        raw = await self._redis.getdel(_code_key(code))
        if raw is None:
            return None
        data = json.loads(raw)
        return uuid.UUID(data["user_id"]) if data["bot"] == bot.value else None

    async def set_online(self, bot: TelegramBot, username: str) -> None:
        await self._redis.set(_online_key(bot), username, ex=ONLINE_TTL_SECONDS)

    async def username(self, bot: TelegramBot) -> str | None:
        raw = await self._redis.get(_online_key(bot))
        return raw.decode() if isinstance(raw, bytes) else raw


class TelegramLinks:
    """Подключения к ботам. Commit делает вызывающий код."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def active(self, bot: TelegramBot) -> list[TelegramLink]:
        """Получатели, у которых доступ есть прямо сейчас: аккаунт включён и роль подходит."""
        rows = await self._session.scalars(
            select(TelegramLink)
            .join(User, User.id == TelegramLink.user_id)
            .where(
                TelegramLink.bot == bot.value,
                User.is_active.is_(True),
                User.role.in_(BOT_ROLES[bot]),
            )
            .order_by(TelegramLink.created_at)
        )
        return list(rows)

    async def of_user(self, bot: TelegramBot, user_id: uuid.UUID) -> TelegramLink | None:
        return next((row for row in await self.active(bot) if row.user_id == user_id), None)

    async def of_chat(self, bot: TelegramBot, chat_id: int) -> TelegramLink | None:
        return next((row for row in await self.active(bot) if row.chat_id == chat_id), None)

    async def connect(self, bot: TelegramBot, user_id: uuid.UUID, chat_id: int) -> bool:
        """False, если у аккаунта нет доступа к боту. Прежнее подключение аккаунта или чата заменяется."""
        user = await self._session.get(User, user_id)
        if user is None or not user.is_active or user.role not in BOT_ROLES[bot]:
            return False
        await self._session.execute(
            delete(TelegramLink).where(
                TelegramLink.bot == bot.value,
                or_(TelegramLink.user_id == user_id, TelegramLink.chat_id == chat_id),
            )
        )
        self._session.add(TelegramLink(bot=bot.value, user_id=user_id, chat_id=chat_id))
        await self._session.flush()
        return True

    async def disconnect(self, bot: TelegramBot, user_id: uuid.UUID) -> None:
        await self._session.execute(
            delete(TelegramLink).where(
                TelegramLink.bot == bot.value, TelegramLink.user_id == user_id
            )
        )

    async def forget_chat(self, bot: TelegramBot, chat_id: int) -> None:
        """Бота заблокировали в Telegram: писать туда больше нельзя."""
        await self._session.execute(
            delete(TelegramLink).where(
                TelegramLink.bot == bot.value, TelegramLink.chat_id == chat_id
            )
        )


async def stats_chats(
    session: AsyncSession,
    settings: Settings,
    *,
    alerts: bool = False,
    connected_before: datetime | None = None,
) -> list[Chat]:
    """Кому слать статистику (или сбои, если `alerts`).

    Пока не подключился ни один администратор, получатель один: чат владельца, указанный при настройке сервера.
    `connected_before`: подключившемуся днём не нужен вчерашний отчёт.
    """
    links = await TelegramLinks(session).active(TelegramBot.STATS)
    if not links:
        owner = settings.telegram_owner_chat
        return [Chat(OWNER_KEY, owner)] if owner else []
    return [
        Chat(link.chat_id, link.chat_id)
        for link in links
        if (link.alerts_enabled or not alerts)
        and (connected_before is None or link.created_at < connected_before)
    ]
