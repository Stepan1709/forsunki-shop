"""Поддельный Telegram: сессия aiogram, которая запоминает запросы вместо отправки."""

import asyncio
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError
from aiogram.methods import GetMe, GetUpdates, SendMediaGroup, SendMessage, TelegramMethod
from aiogram.types import Chat, Message, Update, User

TOKEN = "123456:TESTTESTTESTTESTTESTTESTTESTTEST00"


class FakeTelegram(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.requests: list[TelegramMethod[Any]] = []
        self.failures: dict[int, int] = {}  # чат -> сколько следующих отправок не удастся
        self.fail_albums = 0
        self.blocked: set[int] = set()

    async def make_request(
        self,
        bot: Bot,
        method: TelegramMethod[Any],
        timeout: int | None = None,  # noqa: ASYNC109  (сигнатура aiogram)
    ) -> Any:
        if isinstance(method, GetMe):
            return User(id=123456, is_bot=True, first_name="Бот", username="shop_test_bot")
        if isinstance(method, GetUpdates):
            await asyncio.sleep(0.05)  # настоящий Telegram держит запрос, пока нет сообщений
            return []
        if isinstance(method, SendMessage | SendMediaGroup):
            chat = int(method.chat_id or 0)
            request: TelegramMethod[Any] = method
            if chat in self.blocked:
                raise TelegramForbiddenError(method=request, message="bot was blocked by the user")
            if self.failures.get(chat):
                self.failures[chat] -= 1
                raise TelegramNetworkError(method=request, message="Request timeout error")
            if isinstance(method, SendMediaGroup) and self.fail_albums:
                self.fail_albums -= 1
                raise TelegramNetworkError(method=request, message="Request timeout error")
        self.requests.append(method)
        return True

    async def stream_content(self, *args: Any, **kwargs: Any) -> AsyncGenerator[bytes, None]:
        yield b""

    async def close(self) -> None:
        pass

    def texts(self, chat_id: int | None = None) -> list[str]:
        return [
            r.text
            for r in self.requests
            if isinstance(r, SendMessage) and chat_id in (None, r.chat_id)
        ]

    def albums(self) -> list[SendMediaGroup]:
        return [r for r in self.requests if isinstance(r, SendMediaGroup)]


def fake_bot(session: FakeTelegram) -> Bot:
    return Bot(TOKEN, session=session, default=DefaultBotProperties(parse_mode="HTML"))


async def say(
    dispatcher: Dispatcher, bot: Bot, chat_id: int, text: str, chat_type: str = "private"
) -> None:
    """Сообщение боту от пользователя."""
    message = Message(
        message_id=1,
        date=datetime.now(UTC),
        chat=Chat(id=chat_id, type=chat_type),
        from_user=User(id=chat_id, is_bot=False, first_name="Кто-то"),
        text=text,
    )
    await dispatcher.feed_update(bot, Update(update_id=1, message=message))
