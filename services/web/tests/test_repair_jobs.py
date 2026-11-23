"""Ремонты на карточке клиента: завершение, отмена с причиной, описание работ, сумма."""

import httpx

from tests.conftest import csrf_of
from tests.fake_api import CLIENT_ID, JOB_CLOSED, JOB_ID, FakeApi, client_item, job_item

CARD = f"/admin/repair/clients/{CLIENT_ID}"
JOB = JOB_ID


async def _csrf(session: httpx.AsyncClient) -> str:
    return csrf_of((await session.get(CARD)).text)


# ------------------------------------------------------------------------------------ отображение
async def test_card_shows_job_forms_for_admin(admin: httpx.AsyncClient) -> None:
    page = (await admin.get(CARD)).text
    assert f'action="/admin/repair/jobs/{JOB}"' in page  # описание работ
    assert f'action="/admin/repair/jobs/{JOB}/complete"' in page
    assert f'action="/admin/repair/jobs/{JOB}/cancel"' in page
    assert f'action="/admin/repair/jobs/{JOB}/price"' in page
    assert 'name="price"' in page  # сумма диагностики в форме отмены и поле суммы


async def test_card_shows_job_forms_for_master_without_price(master: httpx.AsyncClient) -> None:
    page = (await master.get(CARD)).text
    assert f'action="/admin/repair/jobs/{JOB}"' in page
    assert f'action="/admin/repair/jobs/{JOB}/complete"' in page
    assert f'action="/admin/repair/jobs/{JOB}/cancel"' in page
    assert f'action="/admin/repair/jobs/{JOB}/price"' not in page  # сумма только у администратора
    assert 'name="price"' not in page


async def test_cancelled_job_with_price_is_shown_as_paid_diagnostics(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    cancelled = job_item(
        status="CANCELLED",
        cancel_reason="client_declined",
        cancel_comment="Дорого",
        price_kopecks=150000,
    )
    api.overrides[f"/admin/repair/clients/{CLIENT_ID}"] = lambda call: httpx.Response(
        200, json={**client_item(), "comment": None, "account_email": None, "jobs": [cancelled]}
    )
    page = (await admin.get(CARD)).text
    assert "Отменён: диагностика 1" in page
    assert "500,00" in page
    assert "Причина отмены:" in page
    assert "Клиент отказался" in page
    assert "Дорого" in page
    assert (
        f'action="/admin/repair/jobs/{JOB}/complete"' not in page
    )  # закрытый ремонт не завершают повторно
    assert 'value="1500.00"' in page  # сумма в поле формы


# ------------------------------------------------------------------------------------ действия
async def test_complete_job_calls_api_and_returns_to_card(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    response = await admin.post(
        f"/admin/repair/jobs/{JOB}/complete",
        data={"csrf_token": await _csrf(admin), "client_id": CLIENT_ID},
    )
    assert response.status_code == 303
    assert response.headers["location"] == CARD
    assert api.called("POST", f"/admin/repair/jobs/{JOB}/complete")
    assert "Ремонт завершён." in (await admin.get(CARD)).text


async def test_master_can_complete_cancel_and_edit(master: httpx.AsyncClient, api: FakeApi) -> None:
    token = await _csrf(master)
    common = {"csrf_token": token, "client_id": CLIENT_ID}
    await master.post(f"/admin/repair/jobs/{JOB}/complete", data=common)
    await master.post(
        f"/admin/repair/jobs/{JOB}/cancel", data={**common, "reason": "other", "price": "1500"}
    )
    await master.post(
        f"/admin/repair/jobs/{JOB}", data={**common, "works_description": "Сделано", "problem": ""}
    )
    assert api.called("POST", f"/admin/repair/jobs/{JOB}/complete")
    assert api.called("POST", f"/admin/repair/jobs/{JOB}/cancel")[-1].json == {
        "reason": "other",
        "comment": None,
    }
    assert not api.called("PUT", f"/admin/repair/jobs/{JOB}/price")  # у мастера сумма игнорируется
    assert api.called("PATCH", f"/admin/repair/jobs/{JOB}")[-1].json == {
        "works_description": "Сделано"
    }


async def test_cancel_sends_reason_comment_then_price_in_kopecks(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    await admin.post(
        f"/admin/repair/jobs/{JOB}/cancel",
        data={
            "csrf_token": await _csrf(admin),
            "client_id": CLIENT_ID,
            "reason": "client_declined",
            "comment": "  Передумал  ",
            "price": "1 500,50",
        },
    )
    assert api.called("POST", f"/admin/repair/jobs/{JOB}/cancel")[-1].json == {
        "reason": "client_declined",
        "comment": "Передумал",
    }
    assert api.called("PUT", f"/admin/repair/jobs/{JOB}/price")[-1].json == {
        "price_kopecks": 150050
    }
    page = (await admin.get(CARD)).text
    assert "Ремонт отменён." in page
    assert "Сумма диагностики сохранена." in page


async def test_cancel_validation_does_not_call_api(admin: httpx.AsyncClient, api: FakeApi) -> None:
    token = await _csrf(admin)
    common = {"csrf_token": token, "client_id": CLIENT_ID}
    await admin.post(f"/admin/repair/jobs/{JOB}/cancel", data={**common, "reason": "потому что"})
    await admin.post(
        f"/admin/repair/jobs/{JOB}/cancel", data={**common, "reason": "other", "price": "дорого"}
    )
    assert not api.called("POST", f"/admin/repair/jobs/{JOB}/cancel")
    assert "Сумма диагностики" in (await admin.get(CARD)).text
    assert (
        await admin.post(f"/admin/repair/jobs/{JOB}/cancel", data=common)
    ).status_code == 422  # причина обязательна


async def test_cancel_conflict_is_a_message_and_price_is_not_sent(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    await admin.post(
        f"/admin/repair/jobs/{JOB_CLOSED}/cancel",
        data={
            "csrf_token": await _csrf(admin),
            "client_id": CLIENT_ID,
            "reason": "other",
            "price": "1500",
        },
    )
    assert not api.called(
        "PUT", f"/admin/repair/jobs/{JOB_CLOSED}/price"
    )  # отмена не удалась: сумму не трогаем
    assert "Недопустимый переход статуса ремонта" in (await admin.get(CARD)).text


async def test_price_is_converted_from_rubles_and_validated(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    token = await _csrf(admin)
    common = {"csrf_token": token, "client_id": CLIENT_ID}
    await admin.post(f"/admin/repair/jobs/{JOB}/price", data={**common, "price": "4 500,50"})
    assert api.called("PUT", f"/admin/repair/jobs/{JOB}/price")[-1].json == {
        "price_kopecks": 450050
    }
    for bad in ("", "много", "-5", "1,234"):
        await admin.post(f"/admin/repair/jobs/{JOB}/price", data={**common, "price": bad})
    assert (
        len(api.called("PUT", f"/admin/repair/jobs/{JOB}/price")) == 1
    )  # неверные суммы до api не дошли
    assert "Сумма: введите рубли" in (await admin.get(CARD)).text


async def test_description_form_validation(admin: httpx.AsyncClient, api: FakeApi) -> None:
    token = await _csrf(admin)
    common = {"csrf_token": token, "client_id": CLIENT_ID}
    await admin.post(
        f"/admin/repair/jobs/{JOB}", data={**common, "works_description": "Сделано", "problem": "я"}
    )
    assert not api.called("PATCH", f"/admin/repair/jobs/{JOB}")
    await admin.post(
        f"/admin/repair/jobs/{JOB}", data={**common, "works_description": "Строка 1\r\nСтрока 2"}
    )
    assert api.called("PATCH", f"/admin/repair/jobs/{JOB}")[-1].json == {
        "works_description": "Строка 1\nСтрока 2"
    }
    await admin.post(
        f"/admin/repair/jobs/{JOB}", data={**common, "works_description": ""}
    )  # пусто = очистить
    assert api.called("PATCH", f"/admin/repair/jobs/{JOB}")[-1].json == {"works_description": None}


# ------------------------------------------------------------------------------------ защита
async def test_job_actions_require_csrf(admin: httpx.AsyncClient, api: FakeApi) -> None:
    for suffix in ("", "/complete", "/cancel", "/price"):
        assert (
            await admin.post(f"/admin/repair/jobs/{JOB}{suffix}", data={"client_id": CLIENT_ID})
        ).status_code == 403
    assert not [c for c in api.calls if "/jobs/" in c.path and c.method != "GET"]


async def test_customer_cannot_use_job_actions(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await buyer.get("/profile")).text)
    for suffix in ("", "/complete", "/cancel", "/price"):
        response = await buyer.post(
            f"/admin/repair/jobs/{JOB}{suffix}",
            data={"csrf_token": token, "client_id": CLIENT_ID, "reason": "other"},
        )
        assert response.status_code == 403, suffix
    assert not [c for c in api.calls if "/jobs/" in c.path]


async def test_master_cannot_set_price(master: httpx.AsyncClient, api: FakeApi) -> None:
    token = await _csrf(master)
    response = await master.post(
        f"/admin/repair/jobs/{JOB}/price",
        data={"csrf_token": token, "client_id": CLIENT_ID, "price": "100"},
    )
    assert response.status_code == 403
    assert not api.called("PUT", f"/admin/repair/jobs/{JOB}/price")


async def test_redirect_target_comes_only_from_a_real_uuid(admin: httpx.AsyncClient) -> None:
    token = await _csrf(admin)
    evil = await admin.post(
        f"/admin/repair/jobs/{JOB}/complete",
        data={"csrf_token": token, "client_id": "https://evil.example/"},
    )
    assert evil.status_code == 303
    assert (
        evil.headers["location"] == "/admin/repair/clients"
    )  # подставленный адрес не используется
