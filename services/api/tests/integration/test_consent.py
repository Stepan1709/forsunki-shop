"""Согласие на обработку персональных данных: регистрация и заявки принимаются только с ним, дата и версия записываются."""

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.cli import create_user
from app.core.config import Settings
from app.core.consent import CONSENT_REQUIRED, CONSENT_VERSION
from app.modules.users.models import UserRole
from tests.integration.test_notifications import REPAIR_BODY, repair_headers
from tests.integration.test_part_requests import PART_BODY

REGISTER = {"email": "consent@example.com", "password": "long-enough-pass"}


async def row(app: FastAPI, sql: str, **params: Any) -> Any:
    async with app.state.resources.engine.connect() as conn:
        return (await conn.execute(text(sql), params)).one_or_none()


# ------------------------------------------------------------------------------------ регистрация
async def test_registration_needs_explicit_consent(app: FastAPI, client: httpx.AsyncClient) -> None:
    for body in (REGISTER, {**REGISTER, "consent": False}, {**REGISTER, "consent": "yes"}):
        response = await client.post("/auth/register", json=body)
        assert response.status_code == 422, body
    assert await row(app, "SELECT 1 FROM users WHERE email = 'consent@example.com'") is None


async def test_registration_error_names_the_consent_field(client: httpx.AsyncClient) -> None:
    response = await client.post("/auth/register", json={**REGISTER, "consent": False})
    body = response.json()
    assert any(CONSENT_REQUIRED in str(error.get("msg")) for error in body["errors"])
    assert any(error["loc"][-1] == "consent" for error in body["errors"])


async def test_registration_records_consent_date_and_version(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    response = await client.post("/auth/register", json={**REGISTER, "consent": True})
    assert response.status_code == 201
    saved = await row(
        app,
        "SELECT consent_at, consent_version FROM users WHERE email = :e",
        e="consent@example.com",
    )
    assert saved is not None
    assert saved.consent_at is not None
    assert saved.consent_version == CONSENT_VERSION


async def test_account_created_by_admin_command_has_no_consent(
    app: FastAPI, infra_settings: Settings
) -> None:
    await create_user(infra_settings, "staff@example.com", "admin-pass-123", UserRole.ADMIN)
    saved = await row(
        app, "SELECT consent_at, consent_version FROM users WHERE email = :e", e="staff@example.com"
    )
    assert saved is not None
    assert saved.consent_at is None
    assert saved.consent_version is None


# ------------------------------------------------------------------------------------ заявки
@pytest.mark.parametrize(
    ("path", "body"), [("/repair-requests", REPAIR_BODY), ("/part-requests", PART_BODY)]
)
async def test_requests_need_explicit_consent(
    app: FastAPI, client: httpx.AsyncClient, path: str, body: dict[str, Any]
) -> None:
    without = {k: v for k, v in body.items() if k != "consent"}
    for payload in (without, {**body, "consent": False}):
        response = await client.post(path, json=payload, headers=repair_headers())
        assert response.status_code == 422
    assert await row(app, "SELECT 1 FROM repair_requests") is None


@pytest.mark.parametrize(
    ("path", "body", "kind"),
    [("/repair-requests", REPAIR_BODY, "repair"), ("/part-requests", PART_BODY, "part")],
)
async def test_requests_record_consent_date_and_version(
    app: FastAPI, client: httpx.AsyncClient, path: str, body: dict[str, Any], kind: str
) -> None:
    response = await client.post(path, json=body, headers=repair_headers())
    assert response.status_code == 201
    saved = await row(
        app, "SELECT consent_at, consent_version FROM repair_requests WHERE kind = :k", k=kind
    )
    assert saved is not None
    assert saved.consent_at is not None
    assert saved.consent_version == CONSENT_VERSION


async def test_honeypot_request_without_consent_is_still_rejected(
    client: httpx.AsyncClient,
) -> None:
    """Согласие проверяется до ловушки для ботов: заявку без него не принимают ни при каких полях."""
    body = {**REPAIR_BODY, "consent": False, "website": "http://spam"}
    response = await client.post(
        "/repair-requests", json=body, headers={"Idempotency-Key": str(uuid.uuid4())}
    )
    assert response.status_code == 422
