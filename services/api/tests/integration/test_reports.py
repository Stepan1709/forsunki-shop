"""Отправка отчётов: каждая часть один раз, повтор после сбоя, свежие просмотры."""

import asyncio
from datetime import date, datetime

import pytest
from fastapi import FastAPI
from redis.asyncio import Redis

from app.core.config import Settings
from app.core.telegram import TelegramError
from app.modules.stats.service import MSK
from app.worker.reports import ReportSender
from app.worker.stats_flush import VIEWS_PREFIX, StatsFlusher

SUNDAY = datetime(2026, 12, 27, 23, 59, tzinfo=MSK)


class FakeTelegram:
    def __init__(self) -> None:
        self.texts: list[str] = []
        self.albums: list[tuple[int, str]] = []
        self.fail_photos = 0

    async def send_message(self, html: str) -> None:
        self.texts.append(html)

    async def send_photos(self, photos: list[bytes], caption: str) -> None:
        if self.fail_photos:
            self.fail_photos -= 1
            raise TelegramError("sendMediaGroup: ConnectTimeout")
        self.albums.append((len(photos), caption))


def make_sender(
    app: FastAPI, telegram: FakeTelegram, now: datetime, **kwargs: object
) -> ReportSender:
    return ReportSender(
        app.state.resources.session_factory,
        telegram,  # type: ignore[arg-type]
        "https://shop.example",
        now=lambda: now,
        **kwargs,  # type: ignore[arg-type]
    )


async def test_sunday_sends_day_and_week_once(app: FastAPI) -> None:
    telegram = FakeTelegram()
    sender = make_sender(app, telegram, SUNDAY)
    assert await sender.run_once() == 3
    assert ["#день" in t for t in telegram.texts] == [True, False]
    assert "неделю 21.12–27.12.2026" in telegram.texts[1]
    assert telegram.albums == [(6, "Графики за неделю 21.12–27.12.2026\n#статистика #неделя")]

    assert await sender.run_once() == 0
    # Перезапуск воркера после полуночи: тот же день уже отправлен.
    after = make_sender(app, telegram, datetime(2026, 12, 28, 0, 10, tzinfo=MSK))
    assert await after.run_once() == 0
    assert len(telegram.texts) == 2


async def test_failed_part_is_retried_without_repeating_the_rest(app: FastAPI) -> None:
    telegram = FakeTelegram()
    telegram.fail_photos = 1
    sender = make_sender(app, telegram, SUNDAY)
    with pytest.raises(TelegramError):
        await sender.run_once()
    assert await sender.run_once() == 1
    assert len(telegram.texts) == 2
    assert len(telegram.albums) == 1


async def test_two_workers_do_not_send_twice(app: FastAPI) -> None:
    telegram = FakeTelegram()
    senders = [make_sender(app, telegram, SUNDAY) for _ in range(2)]
    assert sum(await asyncio.gather(*(s.run_once() for s in senders))) == 3
    assert len(telegram.texts) == 2


async def test_report_includes_views_not_yet_moved_from_redis(
    app: FastAPI, infra_settings: Settings
) -> None:
    redis = Redis.from_url(infra_settings.stats_redis_url)
    try:
        key = f"{VIEWS_PREFIX}{date(2026, 12, 26).isoformat()}"
        await redis.set(key, 1234)
        flusher = StatsFlusher(redis, app.state.resources.session_factory, infra_settings)
        # Плановый перенос идёт одновременно с отчётом: просмотры не должны посчитаться дважды.
        telegram = FakeTelegram()
        saturday = datetime(2026, 12, 26, 23, 59, tzinfo=MSK)
        sender = make_sender(app, telegram, saturday, flush_views=flusher.run_once)
        await asyncio.gather(flusher.run_once(), sender.run_once())
        [text] = telegram.texts
        assert "Просмотры страниц: <b>1 234</b> (накануне 0)" in text
    finally:
        await redis.aclose()
