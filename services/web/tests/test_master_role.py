"""Роль master на сайте: сотрудник без админских разделов."""

import httpx
import pytest
from fastapi import FastAPI

from app.deps import CurrentUser, Forbidden, require_staff
from app.stats import VIEWS_PREFIX, today_key
from tests.fake_api import FakeApi

BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130.0 Safari/537.36"}


def user(role: str) -> CurrentUser:
    return CurrentUser(id="u1", email="x@example.com", role=role)


def test_is_staff_covers_admin_and_master_only() -> None:
    assert user("admin").is_staff
    assert user("master").is_staff
    assert not user("customer").is_staff
    assert not user("master").is_admin  # мастер не администратор


def test_require_staff_dependency() -> None:
    assert require_staff(user("master")).role == "master"
    assert require_staff(user("admin")).role == "admin"
    with pytest.raises(Forbidden):
        require_staff(user("customer"))


async def test_master_can_log_in_and_profile_shows_role(master: httpx.AsyncClient) -> None:
    page = await master.get("/profile")
    assert page.status_code == 200
    assert "Мастер" in page.text


async def test_master_is_denied_on_admin_pages(master: httpx.AsyncClient, api: FakeApi) -> None:
    for path in ("/admin/products", "/admin/about", "/admin/stats", "/admin/categories"):
        assert (await master.get(path)).status_code == 403, path
    assert not [c for c in api.calls if c.path.startswith("/admin/")]  # до api дело не дошло


async def test_master_menu_has_no_admin_sections(master: httpx.AsyncClient) -> None:
    page = (await master.get("/shop")).text
    for link in ("/admin/products", "/admin/about", "/admin/stats", "/admin/categories"):
        assert f'href="{link}"' not in page, link
    assert 'href="/profile"' in page  # при этом пользователь вошёл


async def test_master_views_are_not_counted(app: FastAPI, master: httpx.AsyncClient) -> None:
    await master.get("/shop/bosch-0445110183-1", headers=BROWSER)
    await master.get("/", headers=BROWSER)
    assert await app.state.redis.get(f"{VIEWS_PREFIX}{today_key()}") is None
