"""Отчёты со статистикой в Telegram: каждый день в 23:59 по Москве, а в конце недели, месяца и года ещё и за них.

Отчёт состоит из текста и (кроме ежедневного) альбома графиков. Каждая часть отмечается в `report_deliveries` в одной
транзакции с отправкой: перезапуск воркера не шлёт её повторно, а неудачная отправка повторяется. Дубль возможен в одном
случае: Telegram принял сообщение, а ответ потерялся. Для отчёта это лучше, чем потерять его.
"""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from datetime import date, datetime

import structlog
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.telegram import TelegramClient, TelegramError
from app.modules.stats.charts import render_charts
from app.modules.stats.models import ReportDelivery
from app.modules.stats.schemas import StatsReport
from app.modules.stats.service import MSK, StatsService
from app.modules.stats.telegram_report import (
    TOP,
    Period,
    ReportKind,
    due_day,
    periods_ending,
    report_text,
)

log = structlog.get_logger("reports")

_TICK_SECONDS = 30.0
_MAX_PAUSE_SECONDS = 900.0


class ReportSender:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        telegram: TelegramClient,
        site_url: str,
        flush_views: Callable[[], Awaitable[object]] | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(MSK),
    ) -> None:
        self._session_factory = session_factory
        self._telegram = telegram
        self._site_url = site_url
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
        sent = 0
        for period in periods_ending(day):
            sent += await self._once(period, "text", self.send_text)
            if period.kind is not ReportKind.DAY:
                sent += await self._once(period, "charts", self.send_charts)
        self._finished = day
        return sent

    async def _once(
        self, period: Period, part: str, send: Callable[[Period], Awaitable[None]]
    ) -> bool:
        async with self._session_factory() as session, session.begin():
            # Незавершённая вставка держит ключ: второй воркер подождёт и увидит, что часть уже отправлена.
            claimed = await session.scalar(
                insert(ReportDelivery)
                .values(kind=period.kind.value, period_end=period.end, part=part)
                .on_conflict_do_nothing()
                .returning(ReportDelivery.kind)
            )
            if claimed is None:
                return False
            await send(period)
        log.info("report_sent", kind=period.kind.value, period_end=str(period.end), part=part)
        return True

    async def _report(self, period: Period) -> StatsReport:
        async with self._session_factory() as session:
            return await StatsService(session).report(period.start, period.end, period.group, TOP)

    async def send_text(self, period: Period) -> None:
        previous = period.previous()
        await self._telegram.send_message(
            report_text(
                period,
                await self._report(period),
                await self._report(previous) if previous else None,
                self._site_url,
            )
        )

    async def send_charts(self, period: Period) -> None:
        report = await self._report(period)
        photos = await asyncio.to_thread(render_charts, period, report.points)
        await self._telegram.send_photos(photos, f"Графики за {period.title}\n{period.tags}")

    async def run(self, stop: asyncio.Event) -> None:
        pause = _TICK_SECONDS
        while not stop.is_set():
            try:
                await self.run_once()
                pause = _TICK_SECONDS
            except TelegramError as exc:
                pause = min(pause * 2, _MAX_PAUSE_SECONDS)
                log.warning("report_not_sent", error=str(exc), retry_in=pause)
            except Exception:
                pause = min(pause * 2, _MAX_PAUSE_SECONDS)
                log.exception("report_iteration_failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), pause)
