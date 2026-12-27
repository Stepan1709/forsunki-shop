"""Отчёты со статистикой в Telegram: каждый день в 23:59 по Москве, а в конце недели, месяца и года ещё и за них.

Отчёт состоит из текста и (кроме ежедневного) альбома графиков. Каждая часть для каждого получателя отмечается в
`report_deliveries` в одной транзакции с отправкой: перезапуск воркера не шлёт её повторно, а неудачная повторяется. Дубль возможен в одном
случае: Telegram принял сообщение, а ответ потерялся. Для отчёта это лучше, чем потерять его.
"""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from datetime import date, datetime

import structlog
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.modules.stats.charts import render_charts
from app.modules.stats.models import ReportDelivery
from app.modules.stats.schemas import StatsReport
from app.modules.stats.service import MSK, StatsService
from app.modules.stats.telegram_report import (
    SEND_AT,
    TOP,
    Period,
    ReportKind,
    due_day,
    periods_ending,
    report_text,
)
from app.modules.telegram.client import send_album
from app.modules.telegram.models import TelegramBot
from app.modules.telegram.service import Chat, TelegramLinks, stats_chats

log = structlog.get_logger("reports")

Send = Callable[[int], Awaitable[None]]  # отправка готовой части в чат

_TICK_SECONDS = 30.0
_MAX_PAUSE_SECONDS = 900.0


class ReportSender:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        bot: Bot,
        settings: Settings,
        flush_views: Callable[[], Awaitable[object]] | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(MSK),
    ) -> None:
        self._session_factory = session_factory
        self._bot = bot
        self._settings = settings
        self._flush_views = flush_views
        self._now = now
        self._finished: date | None = None  # за этот день всё отправлено, в БД можно не ходить

    async def run_once(self) -> int:
        """Отправляет всё, чему пришло время. Возвращает число отправленных частей."""
        day = due_day(self._now())
        if day == self._finished:
            return 0
        if self._flush_views is not None:
            # Просмотры переносятся из Redis раз в час: без этого в отчёт не попал бы последний час.
            await self._flush_views()
        async with self._session_factory() as session:
            chats = await stats_chats(
                session,
                self._settings,
                connected_before=datetime.combine(day, SEND_AT, tzinfo=MSK),
            )
        sent = 0
        failure: TelegramAPIError | None = None
        for period in periods_ending(day):
            for part, send in self._parts(period):
                for chat in chats:
                    try:
                        sent += await self._once(period, part, chat, send)
                    except TelegramAPIError as exc:
                        failure = (
                            exc  # сбой у одного получателя не должен оставить без отчёта остальных
                        )
        if failure is not None:
            raise failure
        self._finished = day
        return sent

    async def send_now(self, period: Period) -> int:
        """Отправляет отчёт сразу всем получателям, не отмечая его (пробная отправка). Возвращает число чатов."""
        async with self._session_factory() as session:
            chats = await stats_chats(session, self._settings)
        for _part, send in self._parts(period):
            for chat in chats:
                await send(chat.id)
        return len(chats)

    def _parts(self, period: Period) -> list[tuple[str, Send]]:
        parts: list[tuple[str, Send]] = [("text", self._text_sender(period))]
        if period.kind is not ReportKind.DAY:
            parts.append(("charts", self._charts_sender(period)))
        return parts

    async def _once(self, period: Period, part: str, chat: Chat, send: Send) -> bool:
        async with self._session_factory() as session, session.begin():
            # Незавершённая вставка держит ключ: второй воркер подождёт и увидит, что часть уже отправлена.
            claimed = await session.scalar(
                insert(ReportDelivery)
                .values(kind=period.kind.value, period_end=period.end, part=part, chat_id=chat.key)
                .on_conflict_do_nothing()
                .returning(ReportDelivery.kind)
            )
            if claimed is None:
                return False
            try:
                await send(chat.id)
            except TelegramForbiddenError:  # бота заблокировали
                await TelegramLinks(session).forget_chat(TelegramBot.STATS, chat.id)
                return False
        log.info("report_sent", kind=period.kind.value, period_end=str(period.end), part=part)
        return True

    async def _report(self, period: Period) -> StatsReport:
        async with self._session_factory() as session:
            return await StatsService(session).report(period.start, period.end, period.group, TOP)

    # Текст и картинки готовятся при первой отправке и дальше общие для всех получателей.
    def _text_sender(self, period: Period) -> Send:
        text: str | None = None

        async def send(chat_id: int) -> None:
            nonlocal text
            if text is None:
                previous = period.previous()
                text = report_text(
                    period,
                    await self._report(period),
                    await self._report(previous) if previous else None,
                    self._settings.shop_base_url,
                )
            await self._bot.send_message(chat_id, text)

        return send

    def _charts_sender(self, period: Period) -> Send:
        photos: list[bytes] | None = None

        async def send(chat_id: int) -> None:
            nonlocal photos
            if photos is None:
                report = await self._report(period)
                photos = await asyncio.to_thread(render_charts, period, report.points)
            await send_album(
                self._bot, chat_id, photos, f"Графики за {period.title}\n{period.tags}"
            )

        return send

    async def run(self, stop: asyncio.Event) -> None:
        pause = _TICK_SECONDS
        while not stop.is_set():
            try:
                await self.run_once()
                pause = _TICK_SECONDS
            except TelegramAPIError as exc:
                pause = min(pause * 2, _MAX_PAUSE_SECONDS)
                log.warning("report_not_sent", error=str(exc), retry_in=pause)
            except Exception:
                pause = min(pause * 2, _MAX_PAUSE_SECONDS)
                log.exception("report_iteration_failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), pause)
