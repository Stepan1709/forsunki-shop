"""Боты Telegram (aiogram): создание клиента по настройкам и отправка альбома картинок.

Токен входит в адрес запроса Bot API. aiogram не пишет адреса в логи и вырезает токен из текста своих ошибок, поэтому
ошибки `TelegramAPIError` можно записывать в лог как есть.
"""

import structlog
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.session.base import BaseSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode
from aiogram.types import BufferedInputFile, InputMediaPhoto
from aiogram.utils.token import TokenValidationError

from app.core.config import Settings
from app.modules.telegram.models import TelegramBot

log = structlog.get_logger("telegram")


def create_bot(
    settings: Settings, kind: TelegramBot, session: BaseSession | None = None
) -> Bot | None:
    """Клиент бота или None, если токена нет. Закрыть: `bot.session.close()`."""
    token = settings.telegram_token(kind)
    if token is None:
        return None
    if session is None:
        session = AiohttpSession(api=TelegramAPIServer.from_base(settings.telegram_api_url))
    try:
        return Bot(
            token,
            session=session,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True),
        )
    except TokenValidationError:
        # Опечатка в файле секрета не должна останавливать воркер: письма и оплаты важнее бота.
        log.error("telegram_token_malformed", bot=kind.value)
        return None


async def send_album(bot: Bot, chat_id: int, photos: list[bytes], caption: str) -> None:
    """Альбом из 2–10 картинок PNG; подпись видна под альбомом."""
    await bot.send_media_group(
        chat_id,
        [
            InputMediaPhoto(
                media=BufferedInputFile(data, filename=f"chart{i}.png"),
                caption=caption if i == 0 else None,
            )
            for i, data in enumerate(photos)
        ],
    )
