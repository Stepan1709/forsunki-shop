"""Процесс ботов Telegram: отвечает на команды и рассылает сообщения о сбоях от Alertmanager.

Запуск: `uvicorn app.bot.main:create_bot_app --factory`. Отдельный процесс, а не часть api: о падении магазина должен
сообщать тот, кто не упал вместе с ним. Без токенов процесс работает вхолостую (dev, CI).
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import structlog
from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BotCommand
from fastapi import FastAPI, Request, Response
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.bot.alerts import AlertSender
from app.bot.handlers import build_dispatcher
from app.bot.texts import COMMANDS, DESCRIPTIONS
from app.core.config import Settings
from app.core.logging import configure_logging
from app.core.metrics import metrics_endpoint
from app.modules.telegram.client import create_bot
from app.modules.telegram.models import TelegramBot
from app.modules.telegram.service import LinkCodes

log = structlog.get_logger("bot")

_RETRY_SECONDS = 10.0
_ONLINE_REFRESH_SECONDS = 60.0  # меньше ONLINE_TTL_SECONDS: один пропуск имя не убирает


async def keep_polling(bot: Bot, kind: TelegramBot, dispatcher: Dispatcher) -> None:
    """Описание и меню команд, затем приём сообщений. Работает до отмены задачи.

    Обрывы связи во время опроса aiogram переживает сам, но если Telegram недоступен в момент запуска, опрос
    завершается ошибкой: тогда пробуем начать заново. Непрочитанные команды Telegram хранит сутки.
    """
    while True:
        try:
            await bot.set_my_commands(
                [BotCommand(command=c, description=d) for c, d in COMMANDS[kind].items()]
            )
            await bot.set_my_description(DESCRIPTIONS[kind])
            await dispatcher.start_polling(bot, handle_signals=False, close_bot_session=False)
        except TelegramAPIError as exc:
            log.warning("bot_start_failed", bot=kind.value, error=str(exc))
        except Exception:
            # Задача не должна умереть молча: процесс выглядел бы здоровым, а бот не отвечал.
            log.exception("bot_polling_failed", bot=kind.value)
        await asyncio.sleep(_RETRY_SECONDS)


async def keep_online(bot: Bot, kind: TelegramBot, codes: LinkCodes) -> None:
    """Сообщает сайту имя бота. Связи с Telegram нет: имя устаревает, и кнопка подключения прячется."""
    while True:
        try:
            me = await bot.get_me()
            await codes.set_online(kind, me.username or "")
        except (TelegramAPIError, RedisError) as exc:
            log.warning("bot_offline", bot=kind.value, error=type(exc).__name__)
        except Exception:
            log.exception("bot_presence_failed", bot=kind.value)
        await asyncio.sleep(_ONLINE_REFRESH_SECONDS)


def create_bot_app(
    settings: Settings | None = None, telegram_session: BaseSession | None = None
) -> FastAPI:
    s = settings or Settings()  # type: ignore[call-arg]
    configure_logging(s)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_async_engine(s.database_url, pool_size=3, pool_pre_ping=True)
        redis = Redis.from_url(s.redis_url, decode_responses=True)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        codes = LinkCodes(redis)
        bots: list[Bot] = []
        tasks: list[asyncio.Task[None]] = []
        app.state.alerts = None
        for kind in TelegramBot:
            bot = create_bot(s, kind, telegram_session)
            if bot is None:
                continue
            bots.append(bot)
            dispatcher = build_dispatcher(kind, session_factory, redis, s)
            tasks.append(asyncio.create_task(keep_polling(bot, kind, dispatcher)))
            tasks.append(asyncio.create_task(keep_online(bot, kind, codes)))
            if kind is TelegramBot.STATS:
                app.state.alerts = AlertSender(bot, session_factory, s)
                tasks.append(asyncio.create_task(app.state.alerts.keep_fresh()))
        log.info("bot_process_started", bots=len(bots))
        yield
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for bot in bots:
            await bot.session.close()
        await redis.aclose()
        await engine.dispose()

    app = FastAPI(
        title="Forsunki bots", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/alerts")
    async def alerts(payload: dict[str, Any], request: Request) -> Response:
        """Запрос Alertmanager. 502 просит его повторить: сообщение ни до кого не дошло."""
        sender: AlertSender | None = request.app.state.alerts
        if sender is None or await sender.send(payload):
            return Response(status_code=204)
        return Response(status_code=502)

    app.add_route("/metrics", metrics_endpoint, include_in_schema=False)
    return app
