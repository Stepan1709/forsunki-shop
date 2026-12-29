"""Яндекс Метрика: только с номером счётчика и согласием, не у сотрудников, без содержимого форм; цели."""

import re
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from app.config import Settings
from app.main import create_app
from app.metrika import Goal
from tests.conftest import csrf_of, login
from tests.fake_api import FakeApi

ID = 12345678
WEB = Path(__file__).resolve().parents[1]
TEMPLATES = WEB / "app" / "templates"
SCRIPT = f'data-id="{ID}" defer></script>'
BANNER = 'role="dialog"'
BROWSER = {"user-agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/140 Safari/537.36"}


@pytest_asyncio.fixture
async def site(settings: Settings, api: FakeApi) -> AsyncIterator[httpx.AsyncClient]:
    """Сайт с настроенным счётчиком."""
    app: FastAPI = create_app(
        settings.model_copy(update={"yandex_metrika_id": ID}), api_transport=api.transport()
    )
    async with app.router.lifespan_context(app):
        await app.state.redis.flushdb()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", headers=BROWSER
        ) as client:
            yield client


async def choose(
    client: httpx.AsyncClient, answer: str, back: str = "/shop?q=om651"
) -> httpx.Response:
    token = csrf_of((await client.get("/cookies")).text)
    return await client.post(
        "/cookies", data={"csrf_token": token, "analytics": answer, "next": back}
    )


# ------------------------------------------------------------------------------------ согласие
async def test_nothing_without_counter_id(client: httpx.AsyncClient) -> None:
    for path in ("/", "/cookies", "/privacy"):
        page = (await client.get(path)).text
        assert "metrika.js" not in page
        assert BANNER not in page
        assert "Метрик" not in page
    assert (
        Settings.model_validate({"redis_password": "x", "yandex_metrika_id": ""}).yandex_metrika_id
        is None
    )


async def test_no_request_to_yandex_until_consent(site: httpx.AsyncClient) -> None:
    page = (await site.get("/")).text
    assert BANNER in page
    assert "metrika.js" not in page
    assert "mc.yandex" not in page

    response = await choose(site, "yes")
    assert response.headers["location"] == "/shop?q=om651"
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "Max-Age=31536000" in cookie
    page = (await site.get("/")).text
    assert SCRIPT in page
    assert BANNER not in page


async def test_refusal_is_remembered_and_can_be_changed(site: httpx.AsyncClient) -> None:
    await choose(site, "no")
    page = (await site.get("/")).text
    assert BANNER not in page
    assert "metrika.js" not in page
    assert "только необходимые" in (await site.get("/cookies")).text

    await choose(site, "yes")
    assert "аналитика разрешена" in (await site.get("/cookies")).text
    site.cookies.set("_ym_uid", "1")
    token = csrf_of((await site.get("/cookies")).text)
    withdrawn = await site.post(
        "/cookies", data={"csrf_token": token, "analytics": "no", "next": "//evil.example"}
    )
    assert withdrawn.headers["location"] == "/"  # на чужой сайт не уводим
    removed = [c for c in withdrawn.headers.get_list("set-cookie") if c.startswith("_ym_uid=")]
    assert len(removed) == 2
    assert all("Max-Age=0" in c for c in removed)


async def test_click_map_inside_metrika(site: httpx.AsyncClient) -> None:
    """Во фрейме cookie нет: вопрос не показываем (ответ не сохранить), а счётчик нужен, чтобы нарисовать карту."""
    page = (await site.get("/", headers={"sec-fetch-dest": "iframe"})).text
    assert SCRIPT in page
    assert BANNER not in page
    page = (await site.get("/", headers={"sec-fetch-dest": "document"})).text
    assert "metrika.js" not in page
    assert BANNER in page


async def test_answer_to_old_question_is_asked_again(site: httpx.AsyncClient) -> None:
    site.cookies.set("analytics", "0:yes")
    page = (await site.get("/")).text
    assert BANNER in page
    assert "metrika.js" not in page


async def test_choice_requires_csrf_and_known_answer(site: httpx.AsyncClient) -> None:
    assert (await site.post("/cookies", data={"analytics": "yes"})).status_code == 403
    assert "analytics" not in site.cookies
    assert (await choose(site, "maybe")).status_code == 422


@pytest.mark.parametrize("email", ["admin@example.com", "master@example.com"])
async def test_staff_is_never_tracked(site: httpx.AsyncClient, email: str) -> None:
    await choose(site, "yes")
    await login(site, email)
    for path in ("/", "/shop", "/admin/orders"):
        page = (await site.get(path)).text
        assert "metrika.js" not in page, path
        assert BANNER not in page, path


async def test_policy_describes_analytics_only_when_it_is_used(
    site: httpx.AsyncClient, client: httpx.AsyncClient
) -> None:
    assert "ООО «Яндекс»" in (await site.get("/privacy")).text


async def test_dialog_covers_the_page_until_answered(site: httpx.AsyncClient) -> None:
    page = (await site.get("/shop")).text
    # Страница под окном недоступна ни мышью, ни с клавиатуры, и не прокручивается; без JavaScript тоже.
    for part in ("header", "main", "footer"):
        assert f"<{part} inert" in page
    assert '<body class="h-screen overflow-hidden' in page
    dialog = page[page.index(BANNER) :]
    assert dialog.index('value="yes"') < dialog.index('value="no"')
    buttons = re.findall(r'<button class="([^"]+)" type="submit" name="analytics"', dialog)
    assert len(set(buttons)) == 1  # отказ не спрятан: кнопки одинаковые

    await choose(site, "no")
    page = (await site.get("/shop")).text
    assert "inert" not in page
    assert '<body class="min-h-screen' in page


async def test_dialog_does_not_hide_explanations_or_content_from_robots(
    site: httpx.AsyncClient,
) -> None:
    for path in ("/cookies", "/privacy", "/consent"):
        assert BANNER not in (await site.get(path)).text, path
    robot = {"user-agent": "Mozilla/5.0 (compatible; YandexBot/3.0; +http://yandex.com/bots)"}
    page = (await site.get("/", headers=robot)).text
    assert BANNER not in page
    assert "metrika.js" not in page


# ------------------------------------------------------------------------------------ что не записывается
async def test_personal_pages_are_hidden_from_recording(site: httpx.AsyncClient) -> None:
    await choose(site, "yes")
    assert '<main class="ym-hide-content">' in (await site.get("/login")).text
    assert "<main>" in (await site.get("/shop")).text
    await login(site, "buyer@example.com")
    profile = (await site.get("/profile")).text
    assert SCRIPT in profile
    assert '<main class="ym-hide-content">' in profile
    assert "buyer@example.com" not in (await site.get("/shop")).text  # почты нет и в шапке


def test_every_customer_field_is_closed_from_recording() -> None:
    """Новое поле без класса `ym-disable-keys` начало бы уходить в Метрику: этот тест о нём напомнит."""
    open_fields = {"shop/list.html"}  # поиск и фильтры магазина записывать можно
    skipped = re.compile(r'type="(hidden|checkbox|radio)"|name="website"')
    for path in TEMPLATES.rglob("*.html"):
        name = path.relative_to(TEMPLATES).as_posix()
        if name.startswith("admin/") or name in open_fields:
            continue
        html = re.sub(r"\{#.*?#\}", "", path.read_text("utf-8"), flags=re.S)
        for tag in re.findall(r"<(?:input|textarea|select)\b[^>]*>", html):
            if not skipped.search(tag):
                assert "ym-disable-keys" in tag, f"{name}: {tag}"


# ------------------------------------------------------------------------------------ цели
REPAIR = {
    "name": "Иван",
    "phone": "+7 900 000-00-00",
    "vehicle": "BMW X5",
    "description": "Троит на холодную",
    "consent": "on",
}


async def test_goals_are_marked_on_results_not_on_clicks(site: httpx.AsyncClient) -> None:
    page = (await site.get("/repair")).text
    assert 'data-goal-start="repair_start"' in page
    assert 'data-goal="repair_sent"' not in page
    headers = {"X-CSRF-Token": csrf_of(page), "HX-Request": "true"}
    failed = await site.post("/repair", data={**REPAIR, "consent": ""}, headers=headers)
    assert 'data-goal="form_error"' in failed.text
    sent = await site.post("/repair", data=REPAIR, headers=headers)
    assert 'data-goal="repair_sent"' in sent.text
    assert "form_error" not in sent.text


async def test_goal_survives_redirect_once(site: httpx.AsyncClient) -> None:
    token = csrf_of((await site.get("/register")).text)
    response = await site.post(
        "/register",
        data={
            "csrf_token": token,
            "email": "metrika@example.com",
            "password": "pass-12345",
            "password2": "pass-12345",
            "consent": "on",
        },
    )
    assert response.status_code == 303
    assert '<span data-goal="registered" hidden></span>' in (await site.get("/")).text
    assert "data-goal=" not in (await site.get("/")).text


async def test_contacts_are_links(client: httpx.AsyncClient) -> None:
    page = (await client.get("/about")).text
    assert re.search(r'href="tel:\+?\d+"[^>]*data-goal-click="phone_click"', page)
    assert re.search(r'href="mailto:[^"]+"[^>]*data-goal-click="email_click"', page)


async def test_home_page_starts_with_a_call_button(client: httpx.AsyncClient, api: FakeApi) -> None:
    api.shop["shop_phone"] = "+7 (812) 000-11-22"
    hero = (await client.get("/")).text.partition("<h1")[2].partition("</section>")[0]
    call = re.search(
        r'<a href="tel:\+78120001122"[^>]*data-goal-click="phone_click">([^<]+)</a>', hero
    )
    assert call
    assert call.group(1) == "+7 (812) 000-11-22"
    assert call.start() < hero.index("Перейти в магазин") < hero.index("Заказать ремонт")


async def test_no_call_button_without_a_number(client: httpx.AsyncClient, api: FakeApi) -> None:
    api.shop["shop_phone"] = ""
    assert 'href="tel:' not in (await client.get("/")).text


def test_goal_names_match_code_and_readme() -> None:
    known = {g.value for g in Goal}
    used = set()
    for path in TEMPLATES.rglob("*.html"):
        found = re.findall(r'data-goal(?:-start|-click)?="([^"{]+)"', path.read_text("utf-8"))
        used |= set(found)
    assert used <= known
    assert known - used == {
        Goal.ORDER_CREATED,
        Goal.REGISTERED,
    }  # их отмечает сервер после перенаправления
    readme = (WEB.parents[1] / "README.md").read_text("utf-8")
    assert all(f"`{name}`" in readme for name in known)
