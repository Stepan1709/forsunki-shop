"""База знаний в админке: спорные строки, двигатели, машины, которых не хватает покупателям."""

import re

import httpx

from tests.conftest import csrf_of
from tests.fake_api import FakeApi

HOME = "/admin/knowledge"


def row(page: str, row_id: str) -> str:
    found = re.search(rf'<li id="{row_id}".*?</li>', page, re.S)
    assert found, row_id
    return found.group(0)


async def test_disputed_page_separates_waiting_and_decided(admin: httpx.AsyncClient) -> None:
    page = (await admin.get(HOME)).text
    assert "(ждут решения: 1)" in page
    assert "Уже решено: 2" in page
    waiting = row(page, "parts-11")
    assert "Bosch 0445116024" in waiting
    assert "Форсунка, BMW N57 3.0d" in waiting
    assert "источники спорят &lt;i&gt;" in waiting
    assert 'href="https://example.com/a"' in waiting
    assert "Скрыта" in waiting
    assert 'value="confirmed"' in waiting
    assert 'value="hidden"' in waiting
    # Подтверждённая видна, скрытая нет, у обеих решение можно отменить.
    assert "Видна покупателю" in row(page, "parts-12")
    assert "Скрыта" in row(page, "parts-13")
    for decided in ("parts-12", "parts-13"):
        assert "Отменить решение" in row(page, decided)
    assert "Komatsu WA380-6" in row(page, "links-21")


async def test_decision_is_sent_and_returns_to_the_right_place(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await admin.get(HOME)).text)

    async def decide(what: str, review: str, back: str) -> str:
        response = await admin.post(
            f"{HOME}/{what}/review", data={"csrf_token": token, "review": review, "back": back}
        )
        assert response.status_code == 303
        return response.headers["location"]

    assert await decide("parts/11", "confirmed", HOME) == HOME
    assert api.called("PUT", "/admin/vehicles/parts/11/review")[-1].json == {"review": "confirmed"}
    assert "Теперь покупатели это видят." in (await admin.get(HOME)).text
    engine = f"{HOME}/engines/1"
    assert await decide("links/21", "", engine) == f"{engine}#links-21"
    assert api.called("PUT", "/admin/vehicles/links/21/review")[-1].json == {"review": None}
    for evil in ("https://evil.example/", "//evil.example", "/admin/knowledge/engines/1/../x"):
        assert await decide("parts/11", "hidden", evil) == HOME

    calls = len(api.called("PUT", "/admin/vehicles/parts/11/review"))
    await decide("parts/11", "что-то", HOME)
    assert len(api.called("PUT", "/admin/vehicles/parts/11/review")) == calls
    await decide("parts/9999", "hidden", HOME)
    assert "Запись не найдена" in (await admin.get(HOME)).text


async def test_engines_and_missing_pages(admin: httpx.AsyncClient, api: FakeApi) -> None:
    page = (await admin.get(f"{HOME}/engines?q=n57")).text
    assert api.called("GET", "/admin/vehicles/engines")[-1].params == {"q": "n57"}
    assert 'href="/admin/knowledge/engines/1"' in page
    assert "Ничего не найдено." in (await admin.get(f"{HOME}/engines?q=нет")).text

    engine = (await admin.get(f"{HOME}/engines/1")).text
    assert "N57D30, N57S" in engine
    assert "Детали (3)" in engine
    assert (await admin.get(f"{HOME}/engines/77")).status_code == 404

    missing = (await admin.get(f"{HOME}/missing")).text
    assert "ЗИЛ 130 &lt;b&gt;" in missing
    assert "не указан" in missing


async def test_knowledge_is_for_admin_only(
    client: httpx.AsyncClient, master: httpx.AsyncClient, api: FakeApi
) -> None:
    assert (await master.get(HOME)).status_code == 403
    assert 'href="/admin/knowledge"' not in (await master.get("/")).text
    token = csrf_of((await master.get("/profile")).text)
    denied = await master.post(
        f"{HOME}/parts/11/review", data={"csrf_token": token, "review": "confirmed"}
    )
    assert denied.status_code == 403
    assert not api.called("PUT", "/admin/vehicles/parts/11/review")


async def test_decision_requires_csrf(admin: httpx.AsyncClient, api: FakeApi) -> None:
    response = await admin.post(f"{HOME}/parts/11/review", data={"review": "confirmed"})
    assert response.status_code == 403
    assert not api.called("PUT", "/admin/vehicles/parts/11/review")
