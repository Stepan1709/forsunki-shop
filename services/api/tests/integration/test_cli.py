import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.cli import create_user, set_setting
from app.core.config import Settings
from app.modules.users.models import UserRole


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
