"""Боты: подключение по ссылке из профиля, доступ по роли, команды, сбои и уведомления о заказах."""

import asyncio
import uuid
from typing import Any

import httpx
import pytest
from aiogram import Bot, Dispatcher
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select, text

from app.bot.alerts import AlertSender
from app.bot.handlers import build_dispatcher
from app.bot.main import create_bot_app
from app.core.config import Settings
from app.core.messaging.consumer import MessageContext
from app.core.messaging.errors import TemporaryError
from app.core.outbox import OutboxMessage
from app.modules.telegram.models import TelegramBot, TelegramLink
from app.modules.telegram.service import LinkCodes
from app.worker.subscriptions import build_subscriptions
from app.worker.telegram_handlers import make_telegram_fanout_handler, make_telegram_notify_handler
from tests.fake_telegram import TOKEN, FakeTelegram, fake_bot, say
from tests.integration.test_notifications import REPAIR_BODY, repair_headers

OWNER, ADMIN, MASTER, STRANGER = 100, 201, 202, 666
ALERT = {
    "status": "firing",
    "commonLabels": {"severity": "critical"},
    "alerts": [{"labels": {"alertname": "ApiDown"}, "annotations": {"summary": "Магазин лежит"}}],
}


@pytest.fixture
def owner_settings(infra_settings: Settings) -> Settings:
    return infra_settings.model_copy(update={"telegram_chat_id": str(OWNER)})


@pytest.fixture
def telegram() -> FakeTelegram:
    return FakeTelegram()


@pytest.fixture
def bot(telegram: FakeTelegram) -> Bot:
    return fake_bot(telegram)


def dispatcher(app: FastAPI, settings: Settings, kind: TelegramBot) -> Dispatcher:
    resources = app.state.resources
    return build_dispatcher(kind, resources.session_factory, resources.redis, settings)


async def get_code(
    app: FastAPI, client: httpx.AsyncClient, headers: dict[str, str], kind: TelegramBot
) -> str:
    await LinkCodes(app.state.resources.redis).set_online(kind, "shop_test_bot")
    response = await client.post(f"/telegram/{kind.value}/link", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["url"] == f"https://t.me/shop_test_bot?start={body['code']}"
    return str(body["code"])


async def links(app: FastAPI) -> list[tuple[str, int]]:
    async with app.state.resources.session_factory() as session:
        rows = await session.scalars(select(TelegramLink).order_by(TelegramLink.chat_id))
        return [(row.bot, row.chat_id) for row in rows]


async def set_role(app: FastAPI, email: str, role: str) -> None:
    async with app.state.resources.engine.begin() as conn:
        await conn.execute(
            text("UPDATE users SET role = CAST(:r AS user_role) WHERE email = :e"),
            {"r": role, "e": email},
        )


# ------------------------------------------------------------------------------------ доступ
async def test_api_access_by_role(
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    master_headers: dict[str, str],
    customer_headers: dict[str, str],
) -> None:
    assert (await client.get("/telegram/bots")).status_code == 401
    assert (await client.get("/telegram/bots", headers=customer_headers)).status_code == 403
    own = (await client.get("/telegram/bots", headers=master_headers)).json()
    assert [b["bot"] for b in own] == ["orders"]
    everything = (await client.get("/telegram/bots", headers=admin_headers)).json()
    assert [b["bot"] for b in everything] == ["stats", "orders"]
    for headers, status in ((customer_headers, 403), (master_headers, 403)):
        response = await client.post("/telegram/stats/link", headers=headers)
        assert response.status_code == status
    # Бот не запущен: ссылка никуда бы не вела.
    assert (await client.post("/telegram/stats/link", headers=admin_headers)).status_code == 409


async def test_stranger_gets_only_instructions(
    app: FastAPI, owner_settings: Settings, telegram: FakeTelegram, bot: Bot
) -> None:
    dp = dispatcher(app, owner_settings, TelegramBot.STATS)
    for message in ("/start", "/help", "/logs_off", "привет", "/start выдуманный-код"):
        await say(dp, bot, STRANGER, message)
    assert len(telegram.texts(STRANGER)) == 5
    assert all("/profile#telegram" in t for t in telegram.texts())
    assert "устарела" in telegram.texts()[-1]
    assert await links(app) == []
    await say(dp, bot, -500, "/start", chat_type="group")
    assert telegram.texts(-500) == []


async def test_connect_works_once_and_only_for_its_bot(
    app: FastAPI,
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    owner_settings: Settings,
    telegram: FakeTelegram,
    bot: Bot,
) -> None:
    stats = dispatcher(app, owner_settings, TelegramBot.STATS)
    orders = dispatcher(app, owner_settings, TelegramBot.ORDERS)
    foreign = await get_code(app, client, admin_headers, TelegramBot.STATS)
    await say(orders, bot, ADMIN, f"/start {foreign}")
    assert await links(app) == []

    code = await get_code(app, client, admin_headers, TelegramBot.STATS)
    await say(stats, bot, ADMIN, f"/start {code}")
    welcome = telegram.texts(ADMIN)[-1]
    assert "Бот подключён" in welcome
    assert "/logs_off" in welcome
    await say(stats, bot, STRANGER, f"/start {code}")  # чужой открыл использованную ссылку
    assert await links(app) == [("stats", ADMIN)]
    await say(stats, bot, ADMIN, f"/start {code}")  # повторное нажатие: подсказка, не ошибка
    assert "Что присылает бот" in telegram.texts(ADMIN)[-1]

    [state, _] = (await client.get("/telegram/bots", headers=admin_headers)).json()
    assert (state["connected"], state["alerts_enabled"]) == (True, True)
    # Новый телефон: то же подключение переезжает, а не добавляется.
    code = await get_code(app, client, admin_headers, TelegramBot.STATS)
    await say(stats, bot, 999, f"/start {code}")
    assert await links(app) == [("stats", 999)]
    assert (await client.delete("/telegram/stats", headers=admin_headers)).status_code == 204
    assert await links(app) == []


async def test_role_is_checked_on_connect_and_later(
    app: FastAPI,
    client: httpx.AsyncClient,
    master_headers: dict[str, str],
    owner_settings: Settings,
    telegram: FakeTelegram,
    bot: Bot,
) -> None:
    dp = dispatcher(app, owner_settings, TelegramBot.ORDERS)
    code = await get_code(app, client, master_headers, TelegramBot.ORDERS)
    await set_role(app, "master@example.com", "customer")
    await say(dp, bot, MASTER, f"/start {code}")
    assert "нет доступа" in telegram.texts(MASTER)[-1]

    await set_role(app, "master@example.com", "master")
    code = await get_code(app, client, master_headers, TelegramBot.ORDERS)
    await say(dp, bot, MASTER, f"/start {code}")
    await set_role(app, "master@example.com", "customer")
    await say(dp, bot, MASTER, "/help")
    assert "только для сотрудников" in telegram.texts(MASTER)[-1]


async def test_failure_inside_command_is_answered(
    app: FastAPI, owner_settings: Settings, telegram: FakeTelegram, bot: Bot
) -> None:
    def broken() -> Any:
        raise RuntimeError("база недоступна")

    dp = build_dispatcher(
        TelegramBot.STATS,
        broken,  # type: ignore[arg-type]
        app.state.resources.redis,
        owner_settings,
    )
    await say(dp, bot, ADMIN, "/help")
    assert "временно недоступен" in telegram.texts(ADMIN)[-1]


# ------------------------------------------------------------------------------------ сбои
async def test_alerts_go_to_admins_who_did_not_mute_them(
    app: FastAPI,
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    master_headers: dict[str, str],
    owner_settings: Settings,
    telegram: FakeTelegram,
    bot: Bot,
) -> None:
    dp = dispatcher(app, owner_settings, TelegramBot.STATS)
    sender = AlertSender(bot, app.state.resources.session_factory, owner_settings, pauses=(0, 0))
    assert await sender.send(ALERT)
    assert len(telegram.texts(OWNER)) == 1  # никто не подключён: получает владелец

    await set_role(app, "master@example.com", "admin")
    for headers, chat in ((admin_headers, ADMIN), (master_headers, MASTER)):
        code = await get_code(app, client, headers, TelegramBot.STATS)
        await say(dp, bot, chat, f"/start {code}")
    await say(dp, bot, ADMIN, "/logs_off")
    assert "не узнает никто" not in telegram.texts(ADMIN)[-1]
    telegram.requests.clear()
    assert await sender.send(ALERT)
    assert telegram.texts(OWNER) == telegram.texts(ADMIN) == []
    assert "Магазин лежит" in telegram.texts(MASTER)[0]

    await say(dp, bot, MASTER, "/logs_off")
    assert "не узнает никто" in telegram.texts(MASTER)[-1]
    await say(dp, bot, ADMIN, "/logs_on")
    telegram.requests.clear()
    assert await sender.send(ALERT)
    assert len(telegram.texts(ADMIN)) == 1

    await say(dp, bot, ADMIN, "/stop")
    assert "чат владельца" not in telegram.texts(ADMIN)[-1]
    await say(dp, bot, MASTER, "/stop")
    assert "чат владельца" in telegram.texts(MASTER)[-1]


async def test_alert_retries_blocked_chat_and_dead_database(
    app: FastAPI,
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    owner_settings: Settings,
    telegram: FakeTelegram,
    bot: Bot,
) -> None:
    dp = dispatcher(app, owner_settings, TelegramBot.STATS)
    code = await get_code(app, client, admin_headers, TelegramBot.STATS)
    await say(dp, bot, ADMIN, f"/start {code}")
    sender = AlertSender(bot, app.state.resources.session_factory, owner_settings, pauses=(0, 0))
    telegram.requests.clear()
    telegram.failures[ADMIN] = 2
    assert await sender.send(ALERT)
    assert len(telegram.texts(ADMIN)) == 1
    telegram.failures[ADMIN] = 3
    assert not await sender.send(ALERT)  # Alertmanager повторит

    def broken() -> Any:
        raise ConnectionError

    healthy, sender._session_factory = sender._session_factory, broken  # type: ignore[assignment]
    assert await sender.send(ALERT)  # база лежит: список получателей из памяти
    assert len(telegram.texts(ADMIN)) == 2
    fresh = AlertSender(bot, broken, owner_settings)  # type: ignore[arg-type]
    assert await fresh.send(ALERT)
    assert len(telegram.texts(OWNER)) == 1  # и списка ещё нет: владельцу

    sender._session_factory = healthy
    telegram.blocked.add(ADMIN)
    assert not await sender.send(ALERT)
    assert await links(app) == []


async def test_bot_process_answers_alertmanager_and_reports_its_name(
    app: FastAPI, owner_settings: Settings, telegram: FakeTelegram
) -> None:
    settings = owner_settings.model_copy(update={"telegram_bot_token": SecretStr(TOKEN)})
    process = create_bot_app(settings, telegram)
    transport = httpx.ASGITransport(app=process)
    async with (
        process.router.lifespan_context(process),
        httpx.AsyncClient(transport=transport, base_url="http://bot") as http,
    ):
        assert (await http.get("/health/live")).status_code == 200
        assert (await http.post("/alerts", json=ALERT)).status_code == 204
        assert len(telegram.texts(OWNER)) == 1
        telegram.blocked.add(OWNER)
        assert (await http.post("/alerts", json=ALERT)).status_code == 502
        codes = LinkCodes(app.state.resources.redis)
        for _ in range(50):
            if await codes.username(TelegramBot.STATS):
                break
            await asyncio.sleep(0.05)
        assert await codes.username(TelegramBot.STATS) == "shop_test_bot"
        assert await codes.username(TelegramBot.ORDERS) is None  # его токена нет


# ------------------------------------------------------------------------------------ заказы и заявки
async def test_new_request_reaches_every_employee_without_personal_data(
    app: FastAPI,
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    master_headers: dict[str, str],
    owner_settings: Settings,
    telegram: FakeTelegram,
    bot: Bot,
) -> None:
    dp = dispatcher(app, owner_settings, TelegramBot.ORDERS)
    for headers, chat in ((admin_headers, ADMIN), (master_headers, MASTER)):
        code = await get_code(app, client, headers, TelegramBot.ORDERS)
        await say(dp, bot, chat, f"/start {code}")
    created = await client.post("/repair-requests", json=REPAIR_BODY, headers=repair_headers())
    assert created.status_code == 201
    telegram.requests.clear()

    factory = app.state.resources.session_factory

    def context(session: Any, data: dict[str, Any]) -> MessageContext:
        return MessageContext(session, uuid.uuid4(), "test", None, data, 0)

    async with factory() as session:
        fanout = make_telegram_fanout_handler("request", "request_id")
        await fanout(context(session, {"request_id": created.json()["id"]}))
        await session.commit()
        rows = await session.scalars(
            select(OutboxMessage).where(OutboxMessage.routing_key == "telegram.notify")
        )
        commands = [row.payload for row in rows]
    assert len(commands) == 2

    # Заявку записал сам мастер: ему о ней не сообщаем, администратору сообщаем.
    master = (await client.get("/users/me", headers=master_headers)).json()["id"]
    async with factory() as session:
        data = {"request_id": created.json()["id"], "created_by": master}
        await fanout(context(session, data))
        await session.flush()
        rows = await session.scalars(
            select(OutboxMessage).where(OutboxMessage.routing_key == "telegram.notify")
        )
        assert sum(row.payload["user_id"] == master for row in rows) == 1  # только прежняя
        await session.rollback()

    notify = make_telegram_notify_handler(owner_settings, bot)
    telegram.failures[ADMIN] = 1
    failed = 0
    for data in commands:
        async with factory() as session:
            try:
                await notify(context(session, data))
            except TemporaryError:
                failed += 1
    assert failed == 1  # повторится только копия администратора
    assert telegram.texts(ADMIN) == []
    [message] = telegram.texts(MASTER)
    assert REPAIR_BODY["vehicle"] in message
    assert REPAIR_BODY["name"] not in message
    assert REPAIR_BODY["phone"] not in message

    # Роль сняли между событием и отправкой: сообщения не будет.
    await set_role(app, "admin@example.com", "customer")
    for data in commands:
        async with factory() as session:
            await notify(context(session, data))
    assert telegram.texts(ADMIN) == []


def test_subscriptions_cover_orders_and_requests(infra_settings: Settings) -> None:
    subscriptions = build_subscriptions(infra_settings, None, None)  # type: ignore[arg-type]
    names = {s.spec.name for s in subscriptions}
    assert {"telegram.order_created", "telegram.repair_requested", "telegram.notify"} <= names
