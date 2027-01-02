import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.cli import check_mail, create_user, set_setting
from app.core.config import Settings
from app.modules.users.models import UserRole
from tests.integration.conftest import Mailbox


async def test_create_admin_makes_user_who_can_log_in(
    infra_settings: Settings, app: FastAPI, client: httpx.AsyncClient
) -> None:
    await create_user(infra_settings, "  Boss@Example.com ", "admin-pass-123", UserRole.ADMIN)

    async with app.state.resources.engine.connect() as conn:
        row = (await conn.execute(text("SELECT email, role FROM users"))).one()
    login = await client.post(
        "/auth/login", json={"email": "boss@example.com", "password": "admin-pass-123"}
    )

    assert tuple(row) == ("boss@example.com", "admin")
    assert login.status_code == 200


async def test_set_setting_switches_online_payment_without_admin_login(
    infra_settings: Settings, app: FastAPI, client: httpx.AsyncClient
) -> None:
    await set_setting(infra_settings, "online_payment_enabled", False)
    assert (await client.get("/settings/public")).json()["online_payment_enabled"] is False
    await set_setting(infra_settings, "online_payment_enabled", True)
    assert (await client.get("/settings/public")).json()["online_payment_enabled"] is True


async def test_set_setting_rejects_unknown_key(infra_settings: Settings, app: FastAPI) -> None:
    with pytest.raises(SystemExit, match="Неизвестная настройка"):
        await set_setting(infra_settings, "no_such_setting", True)


async def test_check_mail_sends_a_letter_from_the_shop(
    app: FastAPI, infra_settings: Settings, mailbox: Mailbox
) -> None:
    settings = infra_settings.model_copy(update={"mail_from": "no-reply@example.com"})
    await check_mail(settings, "owner@example.com")
    [letter] = mailbox.to("owner@example.com")
    assert letter["From"] == {"Name": "Forsunki", "Address": "no-reply@example.com"}


async def test_check_mail_explains_the_failure(app: FastAPI, infra_settings: Settings) -> None:
    settings = infra_settings.model_copy(update={"smtp_host": "127.0.0.1", "smtp_port": 1})
    with pytest.raises(SystemExit, match="Письмо не отправлено"):
        await check_mail(settings, "owner@example.com")
