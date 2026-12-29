"""Восстановление пароля: ссылка, одно использование, выход на всех устройствах, скрытность."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select, update

from app.core.config import Settings
from app.core.outbox import OutboxMessage
from app.core.security import read_reset_token, reset_token
from app.modules.users.models import PasswordReset, User
from app.worker.notification_handlers import make_password_reset_handler
from tests.integration.conftest import Mailbox
from tests.integration.test_messaging import Harness, make_spec, send
from tests.integration.test_notifications import smtp, wait_for_mail

EMAIL = "ivan@example.com"
OLD, NEW = "old-password-1", "new-password-2"


async def login(client: httpx.AsyncClient, password: str) -> httpx.Response:
    return await client.post("/auth/login", json={"email": EMAIL, "password": password})


async def register(client: httpx.AsyncClient) -> dict[str, Any]:
    body = {"email": EMAIL, "password": OLD, "consent": True}
    assert (await client.post("/auth/register", json=body)).status_code == 201
    return dict((await login(client, OLD)).json())


async def forgot(client: httpx.AsyncClient, email: str = EMAIL) -> int:
    return (await client.post("/auth/password/forgot", json={"email": email})).status_code


async def link_token(app: FastAPI) -> str:
    async with app.state.resources.session_factory() as session:
        nonce = (await session.scalars(select(PasswordReset.nonce))).one()
    return reset_token(nonce, app.state.settings)


async def reset(client: httpx.AsyncClient, token: str, password: str = NEW) -> int:
    body = {"token": token, "password": password}
    return (await client.post("/auth/password/reset", json=body)).status_code


async def test_new_password_works_and_every_device_is_signed_out(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    tokens = await register(client)
    # Вход был раньше: время в токене хранится с точностью до секунды.
    await asyncio.sleep(1.1)
    assert await forgot(client) == 204
    assert await reset(client, await link_token(app)) == 204

    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    assert (await client.get("/users/me", headers=headers)).status_code == 401
    refresh = {"refresh_token": tokens["refresh_token"]}
    assert (await client.post("/auth/refresh", json=refresh)).status_code == 401
    assert (await login(client, OLD)).status_code == 401
    fresh = await login(client, NEW)
    assert fresh.status_code == 200
    headers = {"Authorization": f"Bearer {fresh.json()['access_token']}"}
    me = (await client.get("/users/me", headers=headers)).json()
    assert me["email_verified"] is True  # письмо дошло, значит, почта его


async def test_link_works_once_even_in_parallel(app: FastAPI, client: httpx.AsyncClient) -> None:
    await register(client)
    await forgot(client)
    token = await link_token(app)
    answers = await asyncio.gather(*(reset(client, token, f"{NEW}-{i}") for i in range(5)))
    assert sorted(answers) == [204, 409, 409, 409, 409]
    assert await reset(client, token) == 409


async def test_expired_replaced_and_forged_links(app: FastAPI, client: httpx.AsyncClient) -> None:
    await register(client)
    await forgot(client)
    first = await link_token(app)
    await app.state.resources.redis.flushdb()  # прошла минута
    await forgot(client)
    assert await reset(client, first) == 409  # новая ссылка отменила прежнюю
    async with app.state.resources.session_factory() as session:
        past = datetime.now(UTC) - timedelta(seconds=1)
        await session.execute(update(PasswordReset).values(expires_at=past))
        await session.commit()
    assert await reset(client, await link_token(app)) == 409
    for forged in ("x", "я", "A" * 64, first[:-4] + "AAAA"):
        assert await reset(client, forged) == 409
    assert (await login(client, OLD)).status_code == 200


async def test_answer_does_not_reveal_accounts(app: FastAPI, client: httpx.AsyncClient) -> None:
    await register(client)
    for email in (EMAIL, "nobody@example.com"):
        assert [await forgot(client, email) for _ in range(2)] == [204, 429]
    async with app.state.resources.session_factory() as session:
        count = await session.scalar(select(func.count()).select_from(PasswordReset))
    assert count == 1


async def test_blocked_account_gets_no_link(app: FastAPI, client: httpx.AsyncClient) -> None:
    await register(client)
    async with app.state.resources.session_factory() as session:
        await session.execute(update(User).values(is_active=False))
        await session.commit()
    assert await forgot(client) == 204
    async with app.state.resources.session_factory() as session:
        assert (await session.scalars(select(PasswordReset))).all() == []


async def test_reset_lifts_login_block(app: FastAPI, client: httpx.AsyncClient) -> None:
    await register(client)
    for _ in range(app.state.settings.login_email_fail_limit):
        await login(client, "forgotten-pass")
    assert (await login(client, OLD)).status_code == 429
    await forgot(client)
    assert await reset(client, await link_token(app)) == 204
    assert (await login(client, NEW)).status_code == 200


async def test_short_password_does_not_spend_the_link(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    await register(client)
    await forgot(client)
    token = await link_token(app)
    assert await reset(client, token, "short") == 422
    assert await reset(client, token) == 204


async def test_letter_has_a_working_link_and_event_has_no_key(
    app: FastAPI,
    client: httpx.AsyncClient,
    harness: Harness,
    publisher: Any,
    infra_settings: Settings,
    mailbox: Mailbox,
) -> None:
    await register(client)
    await forgot(client)
    token = await link_token(app)
    async with app.state.resources.session_factory() as session:
        key = "user.password_reset_requested"
        event = (
            await session.scalars(select(OutboxMessage).where(OutboxMessage.routing_key == key))
        ).one()
    assert token not in str(event.payload)
    spec = make_spec()
    handler = make_password_reset_handler(infra_settings, smtp(infra_settings))
    async with harness.running(spec, handler):
        await send(publisher, spec, event.payload)
        letters = await wait_for_mail(mailbox, EMAIL)
    letter = mailbox.full(letters[0]["ID"])
    link = f"/reset-password?token={token}"
    assert link in letter["Text"].replace("\r\n", "\n")
    assert link in letter["HTML"].replace("&#61;", "=")


@pytest.mark.parametrize("token", ["", "я", "abc", "====", "A" * 64])
def test_broken_token_is_just_unknown(settings: Settings, token: str) -> None:
    assert read_reset_token(token, settings) is None
    nonce = uuid.uuid4()
    assert read_reset_token(reset_token(nonce, settings), settings) == nonce
