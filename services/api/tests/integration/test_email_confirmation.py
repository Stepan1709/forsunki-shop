"""Подтверждение почты кодом: попытки, срок, повторная отправка, смена адреса, заказ и удаление аккаунтов."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, update

from app.core.config import Settings
from app.core.outbox import OutboxMessage
from app.core.security import email_code
from app.modules.users.models import EmailCode, User
from app.worker.retention import RetentionCleaner
from tests.integration.conftest import create_user

VERIFY = "/auth/email/verify"


async def register(client: httpx.AsyncClient, email: str = "ivan@example.com") -> dict[str, str]:
    body = {"email": email, "password": "long-enough-pass"}
    created = await client.post("/auth/register", json={**body, "consent": True})
    assert created.status_code == 201, created.text
    token = (await client.post("/auth/login", json=body)).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def current_code(app: FastAPI, email: str = "ivan@example.com") -> str:
    async with app.state.resources.session_factory() as session:
        nonce = await session.scalar(
            select(EmailCode.nonce)
            .join(User, User.id == EmailCode.user_id)
            .where(User.email == email)
        )
    return email_code(nonce, app.state.settings)


def wrong(code: str) -> str:
    return f"{(int(code) + 1) % 10_000:04d}"


async def verified(client: httpx.AsyncClient, headers: dict[str, str]) -> bool:
    return bool((await client.get("/users/me", headers=headers)).json()["email_verified"])


async def set_code(app: FastAPI, **values: Any) -> None:
    async with app.state.resources.session_factory() as session:
        await session.execute(update(EmailCode).values(**values))
        await session.commit()


async def test_code_confirms_email_and_repeat_is_safe(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    headers = await register(client)
    assert not await verified(client, headers)
    code = await current_code(app)
    for _ in range(2):
        assert (await client.post(VERIFY, json={"code": code}, headers=headers)).status_code == 204
    assert await verified(client, headers)
    assert (await client.post("/auth/email/resend", headers=headers)).status_code == 409


async def test_code_is_not_stored_anywhere(app: FastAPI, client: httpx.AsyncClient) -> None:
    await register(client)
    code = await current_code(app)
    async with app.state.resources.session_factory() as session:
        event = (await session.scalars(select(OutboxMessage))).one()
    assert code not in event.payload.values()


async def test_attempts_are_limited(app: FastAPI, client: httpx.AsyncClient) -> None:
    headers = await register(client)
    code = await current_code(app)
    answers = [
        (await client.post(VERIFY, json={"code": wrong(code)}, headers=headers)) for _ in range(5)
    ]
    assert [a.status_code for a in answers] == [422, 422, 422, 422, 409]
    assert "Осталось попыток: 4" in answers[0].json()["detail"]
    # Верный код после пяти ошибок уже не подходит.
    assert (await client.post(VERIFY, json={"code": code}, headers=headers)).status_code == 409
    assert not await verified(client, headers)


async def test_parallel_guesses_do_not_get_extra_attempts(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    headers = await register(client)
    guess = {"code": wrong(await current_code(app))}
    answers = await asyncio.gather(
        *(client.post(VERIFY, json=guess, headers=headers) for _ in range(12))
    )
    assert sorted(a.status_code for a in answers) == [409] * 8 + [422] * 4


async def test_expired_code_is_rejected(app: FastAPI, client: httpx.AsyncClient) -> None:
    headers = await register(client)
    await set_code(app, expires_at=datetime.now(UTC) - timedelta(seconds=1))
    code = await current_code(app)
    assert (await client.post(VERIFY, json={"code": code}, headers=headers)).status_code == 409


async def test_resend_replaces_code_and_is_limited(app: FastAPI, client: httpx.AsyncClient) -> None:
    headers = await register(client)
    async with app.state.resources.session_factory() as session:
        before = await session.scalar(select(EmailCode.nonce))
    assert (await client.post("/auth/email/resend", headers=headers)).status_code == 204
    again = await client.post("/auth/email/resend", headers=headers)
    assert again.status_code == 429
    assert int(again.headers["retry-after"]) <= 60
    async with app.state.resources.session_factory() as session:
        after = await session.scalar(select(EmailCode.nonce))
        keys = (
            await session.scalars(
                select(OutboxMessage.routing_key).order_by(OutboxMessage.created_at)
            )
        ).all()
    assert before != after
    assert list(keys) == ["user.registered", "user.email_code_requested"]


async def test_wrong_address_can_be_fixed_before_confirmation(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    await create_user(app, "taken@example.com")
    headers = await register(client, "typo@example.com")
    taken = await client.put("/auth/email", json={"email": "taken@example.com"}, headers=headers)
    assert taken.status_code == 409
    await app.state.resources.redis.flushdb()  # прошла минута
    fixed = await client.put("/auth/email", json={"email": "Right@Example.com"}, headers=headers)
    assert fixed.status_code == 204
    code = await current_code(app, "right@example.com")
    assert (await client.post(VERIFY, json={"code": code}, headers=headers)).status_code == 204
    # После подтверждения адрес так не меняют.
    late = await client.put("/auth/email", json={"email": "other@example.com"}, headers=headers)
    assert late.status_code == 409


async def test_order_needs_confirmed_email(
    app: FastAPI, client: httpx.AsyncClient, catalog: dict[str, int]
) -> None:
    _, headers = await create_user(app, "buyer@example.com", verified=False)
    item = f"/cart/items/{catalog['bosch_new']}"
    assert (await client.put(item, json={"quantity": 1}, headers=headers)).status_code == 200
    order = await client.post("/orders", headers={**headers, "Idempotency-Key": str(uuid.uuid4())})
    assert order.status_code == 403
    assert "почту" in order.json()["detail"]


async def test_confirmation_can_be_switched_off(app: FastAPI, client: httpx.AsyncClient) -> None:
    app.state.settings.email_confirmation = False
    try:
        headers = await register(client)
        assert await verified(client, headers)
    finally:
        app.state.settings.email_confirmation = True


async def test_old_unconfirmed_accounts_are_deleted(
    app: FastAPI, client: httpx.AsyncClient, infra_settings: Settings, catalog: dict[str, int]
) -> None:
    week_ago = datetime.now(UTC) - timedelta(days=8)
    people = {
        "stale@example.com": ("customer", False, week_ago),
        "fresh@example.com": ("customer", False, datetime.now(UTC)),
        "confirmed@example.com": ("customer", True, week_ago),
        "staff@example.com": ("master", False, week_ago),
        "with-order@example.com": ("customer", True, week_ago),
    }
    for email, (role, ok, created) in people.items():
        user_id, headers = await create_user(app, email, role, verified=ok)
        if email == "with-order@example.com":
            item = f"/cart/items/{catalog['bosch_new']}"
            await client.put(item, json={"quantity": 1}, headers=headers)
            key = {"Idempotency-Key": str(uuid.uuid4())}
            assert (await client.post("/orders", headers={**headers, **key})).status_code == 201
        async with app.state.resources.session_factory() as session:
            values: dict[str, Any] = {"created_at": created}
            if email == "with-order@example.com":
                values["email_verified_at"] = None
            await session.execute(update(User).where(User.id == user_id).values(**values))
            await session.commit()

    deleted = await RetentionCleaner(app.state.resources.session_factory, infra_settings).run_once()
    assert deleted["users"] == 1
    async with app.state.resources.session_factory() as session:
        left = set((await session.scalars(select(User.email))).all())
    assert "stale@example.com" not in left
    assert set(people) - {"stale@example.com"} <= left


@pytest.mark.parametrize("code", ["", "12", "12345", "abcd", "１２３４"])
async def test_malformed_code(client: httpx.AsyncClient, code: str) -> None:
    headers = await register(client)
    assert (await client.post(VERIFY, json={"code": code}, headers=headers)).status_code == 422
    assert (await client.post(VERIFY, json={"code": "1234"})).status_code == 401
