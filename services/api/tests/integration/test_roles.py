"""Роль master: права сотрудника (require_staff) и отсутствие админских прав."""

from typing import Any

import httpx
from fastapi import Depends, FastAPI
from sqlalchemy import text

from app.cli import create_user
from app.core.config import Settings
from app.modules.users.deps import require_staff
from app.modules.users.models import User, UserRole
from tests.integration.conftest import PASSWORD


def add_staff_route(app: FastAPI) -> None:
    """Временный эндпоинт под require_staff: настоящие разделы для сотрудников появятся в следующих PR."""

    async def staff_only(user: User = Depends(require_staff)) -> dict[str, str]:
        return {"role": user.role.value}

    app.add_api_route("/_test/staff", staff_only, methods=["GET"])


async def test_master_can_log_in_and_sees_own_role(
    client: httpx.AsyncClient, master_headers: dict[str, str]
) -> None:
    me = await client.get("/users/me", headers=master_headers)
    assert me.status_code == 200
    assert me.json()["role"] == "master"
    login = await client.post(
        "/auth/login", json={"email": "master@example.com", "password": PASSWORD}
    )
    assert login.status_code == 200


async def test_require_staff_lets_in_admin_and_master_only(
    app: FastAPI,
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    master_headers: dict[str, str],
    customer_headers: dict[str, str],
) -> None:
    add_staff_route(app)
    assert (await client.get("/_test/staff")).status_code == 401
    assert (await client.get("/_test/staff", headers=customer_headers)).status_code == 403
    admin = await client.get("/_test/staff", headers=admin_headers)
    master = await client.get("/_test/staff", headers=master_headers)
    assert (admin.status_code, admin.json()) == (200, {"role": "admin"})
    assert (master.status_code, master.json()) == (200, {"role": "master"})


async def test_master_is_denied_on_every_admin_only_section(
    client: httpx.AsyncClient, master_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    injector = catalog["bosch_new"]
    calls: list[tuple[str, str, dict[str, Any]]] = [
        ("GET", "/admin/catalog/injectors", {}),
        ("PATCH", f"/admin/catalog/injectors/{injector}", {"json": {"stock": 1}}),
        ("GET", "/admin/catalog/vehicle-categories", {}),
        ("POST", "/admin/catalog/vehicle-categories", {"json": {"name": "Тип"}}),
        ("DELETE", f"/catalog/injectors/{injector}/images/1", {}),
        ("GET", "/admin/content", {}),
        ("PUT", "/admin/content/pages/about_shop", {"json": {"title": "Тема", "body": "Текст"}}),
        ("GET", "/admin/stats", {}),
    ]
    for method, url, kwargs in calls:
        response = await client.request(method, url, headers=master_headers, **kwargs)
        assert response.status_code == 403, (method, url)


async def test_master_cannot_log_in_to_sqladmin(
    client: httpx.AsyncClient, master_headers: dict[str, str]
) -> None:
    response = await client.post(
        "/admin/login",
        data={"username": "master@example.com", "password": PASSWORD},
        follow_redirects=False,
    )
    assert response.status_code == 400  # SQLAdmin показывает форму входа с ошибкой
    assert (await client.get("/admin/", follow_redirects=False)).status_code in (302, 307)


async def test_role_is_read_from_database_on_every_request(
    app: FastAPI,
    client: httpx.AsyncClient,
    master_headers: dict[str, str],
) -> None:
    """Снятая роль перестаёт действовать сразу, хотя выданный токен ещё действителен."""
    add_staff_route(app)
    assert (await client.get("/_test/staff", headers=master_headers)).status_code == 200
    async with app.state.resources.engine.begin() as conn:
        await conn.execute(
            text("UPDATE users SET role = 'customer' WHERE email = 'master@example.com'")
        )
    assert (await client.get("/_test/staff", headers=master_headers)).status_code == 403


async def test_cli_creates_master_and_admin_with_chosen_roles(
    infra_settings: Settings, app: FastAPI, client: httpx.AsyncClient
) -> None:
    await create_user(infra_settings, " Master@Example.com ", "master-pass-123", UserRole.MASTER)
    await create_user(infra_settings, "boss@example.com", "admin-pass-123", UserRole.ADMIN)
    async with app.state.resources.engine.connect() as conn:
        rows = (await conn.execute(text("SELECT email, role FROM users ORDER BY email"))).all()
    assert [tuple(r) for r in rows] == [
        ("boss@example.com", "admin"),
        ("master@example.com", "master"),
    ]
    login = await client.post(
        "/auth/login", json={"email": "master@example.com", "password": "master-pass-123"}
    )
    assert login.status_code == 200
    assert login.json()["access_token"]
