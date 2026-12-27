"""Рассылка сообщений о сбоях подключённым администраторам.

Должна работать, когда сломан магазин, поэтому живёт отдельно от api и воркера, а список получателей держит в памяти:
если недоступна сама база, сообщение уйдёт по последнему известному списку, а без него владельцу.
"""

import asyncio
from typing import Any

import structlog
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.modules.telegram.messages import alert_message
from app.modules.telegram.models import TelegramBot
from app.modules.telegram.service import OWNER_KEY, Chat, TelegramLinks, stats_chats

log = structlog.get_logger("bot")

_REFRESH_SECONDS = 60.0
_DB_TIMEOUT_SECONDS = 5.0


class AlertSender:
    def __init__(
        self,
        bot: Bot,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        pauses: tuple[float, ...] = (2.0, 5.0),
    ) -> None:
        self._bot = bot
        self._session_factory = session_factory
        self._settings = settings
        self._pauses = pauses
        self._known: list[Chat] | None = None

    async def recipients(self) -> list[Chat]:
        try:
            async with asyncio.timeout(_DB_TIMEOUT_SECONDS), self._session_factory() as session:
                self._known = await stats_chats(session, self._settings, alerts=True)
        except Exception as exc:
            log.warning("alert_recipients_from_memory", error=type(exc).__name__)
            if self._known is None:
                owner = self._settings.telegram_owner_chat
                return [Chat(OWNER_KEY, owner)] if owner else []
        return self._known

    async def keep_fresh(self) -> None:
        """Обновляет список в памяти заранее: в момент сбоя базы спрашивать её будет поздно."""
        while True:
            await self.recipients()
            await asyncio.sleep(_REFRESH_SECONDS)

    async def send(self, payload: dict[str, Any]) -> bool:
        """False, если сообщение не дошло ни до кого: тогда Alertmanager повторит запрос позже."""
        chats = await self.recipients()
        text = alert_message(payload, self._settings.shop_base_url)
        results = await asyncio.gather(*(self._deliver(chat, text) for chat in chats))
        log.info("alert_sent", recipients=len(chats), delivered=sum(results))
        return not chats or any(results)

    async def _deliver(self, chat: Chat, text: str) -> bool:
        # Повторяем сами и для каждого отдельно: общий повтор прислал бы дубль тем, кто сообщение уже получил.
        for pause in (*self._pauses, None):
            try:
                await self._bot.send_message(chat.id, text)
                return True
            except TelegramForbiddenError:  # бота заблокировали
                await self._forget(chat)
                return False
            except TelegramAPIError as exc:
                log.warning("alert_not_delivered", error=str(exc), last_attempt=pause is None)
                if pause is not None:
                    await asyncio.sleep(pause)
        return False

    async def _forget(self, chat: Chat) -> None:
        try:
            async with self._session_factory() as session:
                await TelegramLinks(session).forget_chat(TelegramBot.STATS, chat.id)
                await session.commit()
        except Exception as exc:
            log.warning("blocked_chat_not_removed", error=type(exc).__name__)
