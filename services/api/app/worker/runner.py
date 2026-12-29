"""Воркер: consumer'ы RabbitMQ, outbox relay и страховочный обход истечения заказов в одном процессе
(тот же образ, что и api).

Запуск: `python -m app.worker`. Остановка по SIGTERM/SIGINT проходит в таком порядке:
  1. consumer'ы перестают брать новые сообщения (cancel) и дожидаются текущих (с таймаутом);
  2. relay и обход доводят текущую пачку до конца и останавливаются;
  3. закрываются канал публикации, соединение с брокером, HTTP-клиент и пул БД.
Сначала останавливается приём работы, потом закрываются клиенты, которыми эта работа выполняется.
"""

import asyncio
import contextlib
import signal
from collections.abc import Coroutine
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

import aio_pika
import httpx
import structlog
from aio_pika.abc import AbstractRobustConnection
from prometheus_client import start_http_server
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.cache import Cache
from app.core.config import Settings
from app.core.lifespan import create_storage
from app.core.logging import configure_logging
from app.core.mail import SmtpMailer
from app.core.messaging.consumer import Consumer, Subscription
from app.core.messaging.publisher import Publisher
from app.core.messaging.topology import (
    DelayQueueSpec,
    QueueSpec,
    declare_delay_queue,
    declare_exchanges,
    delete_queue_set,
)
from app.core.tracing import setup_tracing, shutdown_tracing
from app.modules.payments.factory import build_gateway
from app.modules.telegram.client import create_bot
from app.modules.telegram.models import TelegramBot
from app.worker.image_variants import ImageVariantMaker
from app.worker.relay import OutboxRelay
from app.worker.reports import ReportSender
from app.worker.retention import RetentionCleaner
from app.worker.stats import StatsCollector
from app.worker.stats_flush import StatsFlusher
from app.worker.subscriptions import RETIRED_QUEUES, build_delay_queues, build_subscriptions
from app.worker.sweeper import ExpirySweeper

log = structlog.get_logger("worker")

_HEARTBEAT_SECONDS = 5.0


class Worker:
    """`subscriptions` и `delay_queues` по умолчанию собираются из настроек; тесты передают свои."""

    def __init__(
        self,
        settings: Settings,
        subscriptions: list[Subscription] | None = None,
        delay_queues: list[DelayQueueSpec] | None = None,
        *,
        run_sweeper: bool = False,
        run_retention: bool = False,
        run_stats_flush: bool = False,
        run_image_variants: bool = False,
    ) -> None:
        self._settings = settings
        self._subscriptions = subscriptions
        self._delay_queues = delay_queues
        self._run_sweeper = run_sweeper
        self._run_retention = run_retention
        self._run_stats_flush = run_stats_flush
        self._run_image_variants = run_image_variants
        self._stack: AsyncExitStack | None = None
        self._consumers: list[Consumer] = []
        self._stop_background = asyncio.Event()
        self._tasks: list[asyncio.Task[None]] = []

    async def start(self) -> None:
        s = self._settings
        async with AsyncExitStack() as stack:
            setup_tracing(s)
            # Первым в стеке, значит закроется последним: спаны успевают уйти.
            stack.callback(shutdown_tracing)
            # pool_pre_ping: после перезапуска Postgres старые соединения заменяются, а не дают ошибку обработчику.
            engine = create_async_engine(
                s.database_url, pool_size=s.db_pool_size, pool_pre_ping=True
            )
            stack.push_async_callback(engine.dispose)
            session_factory = async_sessionmaker(engine, expire_on_commit=False)

            connection = await aio_pika.connect_robust(
                s.rabbitmq_url, client_properties={"connection_name": s.service_name}
            )
            stack.push_async_callback(connection.close)
            publisher = await Publisher.open(connection)
            stack.push_async_callback(publisher.close)

            subscriptions = self._subscriptions
            if subscriptions is None:
                subscriptions = self._default_subscriptions(stack)
            # Очереди с задержкой объявляются ДО consumer'ов и вместе с ними: сообщение, вернувшееся из такой очереди
            # в обмен, не имеющий подходящей очереди, было бы потеряно (dead-lettering не бывает mandatory).
            await self._prepare_queues(stack, connection)
            for subscription in subscriptions:
                consumer = Consumer(
                    subscription,
                    connection,
                    session_factory,
                    publisher,
                    default_prefetch=s.consumer_prefetch,
                    shutdown_timeout=s.worker_shutdown_timeout_seconds,
                )
                await consumer.start()
                self._consumers.append(consumer)

            relay = OutboxRelay(
                session_factory,
                publisher,
                batch_size=s.relay_batch_size,
                poll_interval=s.relay_poll_interval_seconds,
            )
            self._spawn("relay", relay.run(self._stop_background))
            await self._start_background(stack, session_factory)
            # Успешный старт: закрытием ресурсов дальше управляет stop(), а не выход из этого блока.
            self._stack = stack.pop_all()
        log.info("worker_started", consumers=[c.name for c in self._consumers])

    def _spawn(self, name: str, loop: Coroutine[Any, Any, None]) -> None:
        self._tasks.append(asyncio.create_task(loop, name=name))

    def _default_subscriptions(self, stack: AsyncExitStack) -> list[Subscription]:
        """Все подписки магазина и клиенты, которые им нужны: платёжный провайдер, почта, бот заказов."""
        s = self._settings
        http = httpx.AsyncClient(timeout=s.payment_request_timeout_seconds)
        stack.push_async_callback(http.aclose)
        orders_bot = create_bot(s, TelegramBot.ORDERS)
        if orders_bot is not None:
            stack.push_async_callback(orders_bot.session.close)
        mailer = SmtpMailer(
            s.smtp_host,
            s.smtp_port,
            s.smtp_timeout_seconds,
            security=s.smtp_security,
            username=s.smtp_username,
            password=s.smtp_password_value,
        )
        return build_subscriptions(s, build_gateway(s, http), mailer, orders_bot)

    async def _prepare_queues(
        self, stack: AsyncExitStack, connection: AbstractRobustConnection
    ) -> None:
        """Объявляет очереди с задержкой и удаляет те, у которых больше нет обработчика."""
        channel = await connection.channel()
        stack.push_async_callback(channel.close)
        events, _ = await declare_exchanges(channel)
        for name in RETIRED_QUEUES:
            delays = tuple(self._settings.consumer_retry_delays_seconds)
            await delete_queue_set(channel, QueueSpec(name, (), delays))
        delay_queues = self._delay_queues
        if delay_queues is None:
            delay_queues = build_delay_queues(self._settings)
        for spec in delay_queues:
            await declare_delay_queue(channel, spec, events)

    async def _start_background(
        self, stack: AsyncExitStack, session_factory: async_sessionmaker[AsyncSession]
    ) -> None:
        """Периодические задачи. Каждая сама переживает свои ошибки и останавливается по флагу."""
        s, stop = self._settings, self._stop_background
        if self._run_sweeper:
            self._spawn("sweeper", ExpirySweeper(session_factory, s).run(stop))
        if self._run_retention:
            self._spawn("retention", RetentionCleaner(session_factory, s).run(stop))
        if self._run_stats_flush:
            # Redis сайта: отдельная база со счётчиками просмотров.
            stats_redis = Redis.from_url(s.stats_redis_url)
            stack.push_async_callback(stats_redis.aclose)
            flusher = StatsFlusher(stats_redis, session_factory, s)
            self._spawn("stats_flush", flusher.run(stop))
            stats_bot = create_bot(s, TelegramBot.STATS)
            if stats_bot is not None:
                stack.push_async_callback(stats_bot.session.close)
                reports = ReportSender(session_factory, stats_bot, s, flush_views=flusher.run_once)
                self._spawn("reports", reports.run(stop))
        if self._run_image_variants:
            redis = Redis.from_url(s.redis_url, decode_responses=True)
            stack.push_async_callback(redis.aclose)
            cache = Cache(redis, s.cache_lock_ttl_seconds)
            variants = ImageVariantMaker(session_factory, await create_storage(stack, s), cache)
            self._spawn("image_variants", variants.run(stop))
        if s.worker_metrics_port is not None:
            # Воркер не веб-сервис, поэтому метрики отдаёт отдельный маленький HTTP-сервер в своём потоке.
            server, _thread = start_http_server(s.worker_metrics_port)
            stack.callback(server.shutdown)
            self._spawn(
                "stats", StatsCollector(session_factory, s.metrics_refresh_seconds).run(stop)
            )
        if s.worker_heartbeat_path:
            self._spawn("heartbeat", self._heartbeat(Path(s.worker_heartbeat_path)))

    async def stop(self) -> None:
        log.info("worker_stopping")
        # 1. Перестаём принимать работу и ждём текущие сообщения.
        await asyncio.gather(*(c.stop() for c in self._consumers))
        # 2. Фоновые циклы (relay, обход) доводят текущую пачку до конца.
        self._stop_background.set()
        for task in self._tasks:
            if task.get_name() == "heartbeat":
                task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        # 3. Закрываем клиентов в обратном порядке создания.
        if self._stack is not None:
            await self._stack.aclose()
        log.info("worker_stopped")

    @staticmethod
    async def _heartbeat(path: Path) -> None:
        """Обновляет файл раз в несколько секунд: по его возрасту healthcheck узнаёт, что цикл жив."""
        while True:
            await asyncio.to_thread(path.touch)
            await asyncio.sleep(_HEARTBEAT_SECONDS)


async def _amain(settings: Settings) -> None:
    worker = Worker(
        settings,
        run_sweeper=True,
        run_retention=True,
        run_stats_flush=True,
        run_image_variants=True,
    )
    await worker.start()

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop_event.set)
    await stop_event.wait()
    await worker.stop()


def main() -> None:
    settings = Settings()  # type: ignore[call-arg]
    configure_logging(settings)
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_amain(settings))


if __name__ == "__main__":
    main()
