"""Новые заказы и заявки в Telegram.

Событие сначала раскладывается на отдельные команды `telegram.notify`, по одной на сотрудника. Поэтому если одному
сообщение не ушло, повторяется только его копия, остальные дубля не получат.
"""

import uuid

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from sqlalchemy import select

from app.core.config import Settings
from app.core.messaging.consumer import Handler, MessageContext
from app.core.messaging.errors import PermanentError, TemporaryError
from app.core.outbox import OutboxEventSink
from app.modules.orders.models import Order, OrderItem
from app.modules.repair.models import RepairRequest
from app.modules.telegram.messages import order_message, request_message
from app.modules.telegram.models import TelegramBot
from app.modules.telegram.service import TelegramLinks

NOTIFY_KEY = "telegram.notify"


def _uuid(ctx: MessageContext, field: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(ctx.data[field]))
    except (KeyError, ValueError) as exc:
        raise PermanentError(f"В событии {ctx.event_type} нет корректного поля {field}") from exc


def make_telegram_fanout_handler(kind: str, id_field: str) -> Handler:
    async def handler(ctx: MessageContext) -> None:
        subject_id = _uuid(ctx, id_field)
        events = OutboxEventSink(ctx.session)
        for link in await TelegramLinks(ctx.session).active(TelegramBot.ORDERS):
            await events.publish(
                NOTIFY_KEY,
                {"kind": kind, "subject_id": str(subject_id), "user_id": str(link.user_id)},
            )

    return handler


def make_telegram_notify_handler(settings: Settings, bot: Bot | None) -> Handler:
    async def handler(ctx: MessageContext) -> None:
        links = TelegramLinks(ctx.session)
        # Доступ проверяется ещё раз: за время повторов сотрудник мог отключиться или потерять роль.
        link = await links.of_user(TelegramBot.ORDERS, _uuid(ctx, "user_id"))
        if bot is None or link is None:
            return
        text = await _text(ctx, settings.shop_base_url)
        if text is None:
            return  # заказ или заявку уже удалили
        try:
            await bot.send_message(link.chat_id, text)
        except TelegramForbiddenError:  # бота заблокировали
            await links.forget_chat(TelegramBot.ORDERS, link.chat_id)
        except TelegramAPIError as exc:
            raise TemporaryError(str(exc)) from exc

    return handler


async def _text(ctx: MessageContext, site_url: str) -> str | None:
    subject_id = _uuid(ctx, "subject_id")
    if ctx.data.get("kind") == "order":
        order = await ctx.session.get(Order, subject_id)
        if order is None:
            return None
        items = await ctx.session.scalars(
            select(OrderItem)
            .where(OrderItem.order_id == subject_id)
            .order_by(OrderItem.injector_id)
        )
        return order_message(order, list(items), site_url)
    request = await ctx.session.get(RepairRequest, subject_id)
    return request_message(request, site_url) if request is not None else None
