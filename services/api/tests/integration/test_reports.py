"""Отправка отчётов: каждая часть один раз, повтор после сбоя, свежие просмотры."""

import asyncio
from datetime import date, datetime

import pytest
from aiogram.exceptions import TelegramAPIError
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import select

from app.core.config import Settings
from app.modules.stats.service import MSK
from app.modules.telegram.models import TelegramLink
from app.modules.users.models import User, UserRole
from app.worker.reports import ReportSender
from app.worker.stats_flush import VIEWS_PREFIX, StatsFlusher
from tests.fake_telegram import FakeTelegram, fake_bot

OWNER = 100
SUNDAY = datetime(2026, 12, 27, 23, 59, tzinfo=MSK)


def make_sender(
    app: FastAPI, telegram: FakeTelegram, now: datetime, **kwargs: object
) -> ReportSender:
    settings = app.state.settings.model_copy(update={"telegram_chat_id": str(OWNER)})
    return ReportSender(
        app.state.resources.session_factory,
        fake_bot(telegram),
        settings,
        now=lambda: now,
        **kwargs,  # type: ignore[arg-type]
    )


async def test_sunday_sends_day_and_week_once(app: FastAPI) -> None:
    telegram = FakeTelegram()
    sender = make_sender(app, telegram, SUNDAY)
    assert await sender.run_once() == 3
    assert ["#день" in t for t in telegram.texts()] == [True, False]
    assert "неделю 21.12–27.12.2026" in telegram.texts()[1]
    [album] = telegram.albums()
    assert len(album.media) == 6
    assert album.media[0].caption == "Графики за неделю 21.12–27.12.2026\n#статистика #неделя"

    assert await sender.run_once() == 0
    # Перезапуск воркера после полуночи: тот же день уже отправлен.
    after = make_sender(app, telegram, datetime(2026, 12, 28, 0, 10, tzinfo=MSK))
    assert await after.run_once() == 0
    assert len(telegram.texts()) == 2


async def test_failed_part_is_retried_without_repeating_the_rest(app: FastAPI) -> None:
    telegram = FakeTelegram()
    telegram.fail_albums = 1
    sender = make_sender(app, telegram, SUNDAY)
    with pytest.raises(TelegramAPIError):
        await sender.run_once()
    assert await sender.run_once() == 1
    assert len(telegram.texts()) == 2
    assert len(telegram.albums()) == 1


async def test_two_workers_do_not_send_twice(app: FastAPI) -> None:
    telegram = FakeTelegram()
    senders = [make_sender(app, telegram, SUNDAY) for _ in range(2)]
    assert sum(await asyncio.gather(*(s.run_once() for s in senders))) == 3
    assert len(telegram.texts()) == 2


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
        [text] = telegram.texts()
        assert "Просмотры страниц: <b>1 234</b> (накануне 0)" in text
    finally:
        await redis.aclose()


async def test_every_admin_gets_report_even_if_another_chat_fails(app: FastAPI) -> None:
    saturday = datetime(2026, 12, 26, 23, 59, tzinfo=MSK)
    async with app.state.resources.session_factory() as session:
        # Последний подключился уже после отправки отчётов за этот день.
        for chat, hour in ((1, 10), (2, 11), (3, 12), (4, 23)):
            email = f"a{chat}@example.com"
            user = User(email=email, password_hash="x", role=UserRole.ADMIN)
            session.add(user)
            await session.flush()
            moment = datetime(2026, 12, 27 if chat == 4 else 26, hour, tzinfo=MSK)
            session.add(TelegramLink(bot="stats", user_id=user.id, chat_id=chat, created_at=moment))
        await session.commit()
    telegram = FakeTelegram()
    telegram.failures[1] = 1
    telegram.blocked.add(2)
    sender = make_sender(app, telegram, saturday)
    with pytest.raises(TelegramAPIError):
        await sender.run_once()
    assert [len(telegram.texts(chat)) for chat in (1, 2, 3)] == [0, 0, 1]
    assert await sender.run_once() == 1  # только тому, кому не дошло
    assert [len(telegram.texts(chat)) for chat in (1, 2, 3, 4, OWNER)] == [1, 0, 1, 0, 0]
    async with app.state.resources.session_factory() as session:
        chats = set(await session.scalars(select(TelegramLink.chat_id)))
    assert chats == {1, 3, 4}  # заблокировавший бота отключён
