"""Команды ботов: роутеры aiogram.

Порядок роутеров: подключение по ссылке, команды подключённых сотрудников, ответ всем остальным. Роутеры создаются
функциями: один и тот же роутер нельзя добавить в два диспетчера, а ботов два.
"""

from collections.abc import Awaitable, Callable
from html import escape
from typing import Any

import structlog
from aiogram import BaseMiddleware, Dispatcher, F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command, CommandObject, CommandStart, Filter
from aiogram.types import ErrorEvent, Message, TelegramObject
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot import texts
from app.core.config import Settings
from app.modules.telegram.models import TelegramBot, TelegramLink
from app.modules.telegram.service import LinkCodes, TelegramLinks, stats_chats

log = structlog.get_logger("bot")


class SessionMiddleware(BaseMiddleware):
    """Одна сессия БД на сообщение, как одна на запрос в api. Commit делает обработчик."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        async with self._session_factory() as session:
            return await handler(event, {**data, "session": session})


class Connected(Filter):
    """Чат подключён к аккаунту, у которого есть доступ прямо сейчас. Передаёт подключение обработчику."""

    async def __call__(
        self, message: Message, session: AsyncSession, kind: TelegramBot
    ) -> bool | dict[str, Any]:
        link = await TelegramLinks(session).of_chat(kind, message.chat.id)
        return {"link": link} if link is not None else False


def _about(kind: TelegramBot, link: TelegramLink) -> str:
    text = texts.ABOUT[kind]
    if kind is TelegramBot.STATS and not link.alerts_enabled:
        text += f"\n\n{texts.LOGS_OFF_NOW}"
    return text


def _how_to_connect(reason: str, settings: Settings) -> str:
    return f"{reason}\n\n{texts.HOW_TO_CONNECT.format(url=escape(settings.shop_base_url))}"


def connect_router() -> Router:
    router = Router(name="connect")

    @router.message(CommandStart(deep_link=True))
    async def connect(
        message: Message,
        command: CommandObject,
        session: AsyncSession,
        codes: LinkCodes,
        kind: TelegramBot,
        settings: Settings,
    ) -> None:
        links = TelegramLinks(session)
        user_id = await codes.consume(kind, (command.args or "").strip())
        if user_id is not None:
            if await links.connect(kind, user_id, message.chat.id):
                await session.commit()
                await message.answer(f"{texts.CONNECTED}\n\n{texts.ABOUT[kind]}")
            else:
                await message.answer(texts.NO_ACCESS)
            return
        # Повторное нажатие той же ссылки: подключённому показываем подсказку, а не ошибку.
        link = await links.of_chat(kind, message.chat.id)
        await message.answer(
            _about(kind, link) if link else _how_to_connect(texts.LINK_EXPIRED, settings)
        )

    return router


def staff_router(kind: TelegramBot) -> Router:
    router = Router(name="staff")
    router.message.filter(Connected())

    @router.message(CommandStart())
    @router.message(Command("help"))
    async def show_help(message: Message, link: TelegramLink) -> None:
        await message.answer(_about(kind, link))

    @router.message(Command("stop"))
    async def stop(
        message: Message, link: TelegramLink, session: AsyncSession, settings: Settings
    ) -> None:
        links = TelegramLinks(session)
        await links.disconnect(kind, link.user_id)
        await session.commit()
        text = texts.STOPPED
        if (
            kind is TelegramBot.STATS
            and settings.telegram_owner_chat is not None
            and not await links.active(kind)
        ):
            text += f"\n\n{texts.STOPPED_LAST}"
        await message.answer(text)

    if kind is TelegramBot.STATS:

        @router.message(Command("logs_on", "logs_off"))
        async def switch_logs(
            message: Message,
            command: CommandObject,
            link: TelegramLink,
            session: AsyncSession,
            settings: Settings,
        ) -> None:
            link.alerts_enabled = command.command == "logs_on"
            await session.commit()
            text = texts.LOGS_ON if link.alerts_enabled else texts.LOGS_OFF
            if not await stats_chats(session, settings, alerts=True):
                text += f"\n\n{texts.LOGS_OFF_LAST}"
            await message.answer(text)

    @router.message()
    async def unknown(message: Message) -> None:
        await message.answer(texts.UNKNOWN)

    return router


def stranger_router() -> Router:
    router = Router(name="stranger")

    @router.message()
    async def refuse(message: Message, settings: Settings) -> None:
        await message.answer(_how_to_connect(texts.STAFF_ONLY, settings))

    return router


def build_dispatcher(
    kind: TelegramBot,
    session_factory: async_sessionmaker[AsyncSession],
    redis: Redis,
    settings: Settings,
) -> Dispatcher:
    dispatcher = Dispatcher(kind=kind, settings=settings, codes=LinkCodes(redis))
    # В группе сообщения увидели бы все её участники, поэтому бот отвечает только в личном чате.
    dispatcher.message.filter(F.chat.type == ChatType.PRIVATE)
    # Внешний middleware: сессия нужна уже фильтру Connected.
    dispatcher.message.outer_middleware(SessionMiddleware(session_factory))
    dispatcher.include_routers(connect_router(), staff_router(kind), stranger_router())

    @dispatcher.errors()
    async def on_error(event: ErrorEvent) -> None:
        log.error("bot_command_failed", bot=kind.value, exc_info=event.exception)
        if event.update.message is not None:
            await event.update.message.answer(texts.UNAVAILABLE)

    return dispatcher
