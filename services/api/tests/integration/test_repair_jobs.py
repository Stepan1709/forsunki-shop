"""Ремонты: завершение, отмена с причиной, описание работ, сумма и закрытие заявки."""

import asyncio
import uuid
from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy import text

from tests.integration.test_repair_clients import BASE, accept, add_request, create_client


async def new_job(
    client: httpx.AsyncClient, headers: dict[str, str], **fields: Any
) -> dict[str, Any]:
    owner = await create_client(client, headers, phone=f"89{uuid.uuid4().int % 10**9:09d}")
    body = {"vehicle": "ВАЗ 2114", "problem": "Дымит при разгоне", **fields}
    response = await client.post(f"{BASE}/clients/{owner['id']}/jobs", json=body, headers=headers)
    assert response.status_code == 201, response.text
    job: dict[str, Any] = response.json()
    return job


async def row(app: FastAPI, sql: str, **params: Any) -> Any:
    async with app.state.resources.engine.connect() as conn:
        return (await conn.execute(text(sql), params)).one()


# ------------------------------------------------------------------------------------ завершение
async def test_complete_closes_job_and_is_safe_to_repeat(
    app: FastAPI,
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    master_headers: dict[str, str],
) -> None:
    job = await new_job(client, admin_headers)
    url = f"{BASE}/jobs/{job['id']}/complete"

    done = await client.post(url, headers=master_headers)
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["status"] == "DONE"
    assert body["closed_at"] is not None
    assert body["cancel_reason"] is None

    again = await client.post(url, headers=admin_headers)  # повторное нажатие
    assert again.status_code == 200
    assert again.json()["closed_at"] == body["closed_at"]  # время закрытия не «обновилось»
    assert (await row(app, "SELECT status FROM repair_jobs WHERE id = :i", i=job["id"]))[
        0
    ] == "DONE"


async def test_parallel_completes_all_succeed_and_close_once(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    job = await new_job(client, admin_headers)
    responses = await asyncio.gather(
        *(client.post(f"{BASE}/jobs/{job['id']}/complete", headers=admin_headers) for _ in range(6))
    )
    assert [r.status_code for r in responses] == [200] * 6
    assert len({r.json()["closed_at"] for r in responses}) == 1  # закрыт один раз


async def test_parallel_complete_and_cancel_exactly_one_wins(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    job = await new_job(client, admin_headers)
    complete = client.post(f"{BASE}/jobs/{job['id']}/complete", headers=admin_headers)
    cancel = client.post(
        f"{BASE}/jobs/{job['id']}/cancel", json={"reason": "other"}, headers=admin_headers
    )
    results = await asyncio.gather(complete, cancel)
    assert sorted(r.status_code for r in results) == [200, 409]  # итоговый статус только один
    final = await row(
        app, "SELECT status, cancel_reason FROM repair_jobs WHERE id = :i", i=job["id"]
    )
    assert (final[0] == "DONE") == (
        final[1] is None
    )  # причина есть тогда и только тогда, когда отменён


# ------------------------------------------------------------------------------------ отмена
async def test_cancel_requires_reason_and_stores_it(
    client: httpx.AsyncClient, admin_headers: dict[str, str], master_headers: dict[str, str]
) -> None:
    job = await new_job(client, admin_headers)
    url = f"{BASE}/jobs/{job['id']}/cancel"
    for bad in ({}, {"reason": "потому что"}, {"reason": None}):
        assert (await client.post(url, json=bad, headers=master_headers)).status_code == 422, bad

    cancelled = await client.post(
        url,
        json={"reason": "client_declined", "comment": "  Передумал после диагностики  "},
        headers=master_headers,
    )
    assert cancelled.status_code == 200, cancelled.text
    body = cancelled.json()
    assert (body["status"], body["cancel_reason"], body["cancel_comment"]) == (
        "CANCELLED",
        "client_declined",
        "Передумал после диагностики",
    )
    assert body["closed_at"] is not None


async def test_all_cancel_reasons_are_accepted(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    for reason in ("client_declined", "not_repairable", "other"):
        job = await new_job(client, admin_headers)
        response = await client.post(
            f"{BASE}/jobs/{job['id']}/cancel", json={"reason": reason}, headers=admin_headers
        )
        assert response.status_code == 200
        assert response.json()["cancel_reason"] == reason


async def test_repeat_cancel_is_safe_and_keeps_first_reason(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    job = await new_job(client, admin_headers)
    url = f"{BASE}/jobs/{job['id']}/cancel"
    await client.post(url, json={"reason": "not_repairable"}, headers=admin_headers)
    again = await client.post(
        url, json={"reason": "other", "comment": "позже"}, headers=admin_headers
    )
    assert again.status_code == 200
    assert again.json()["cancel_reason"] == "not_repairable"  # повтор ничего не перезаписал


async def test_transitions_between_final_statuses_are_conflicts(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    done = await new_job(client, admin_headers)
    await client.post(f"{BASE}/jobs/{done['id']}/complete", headers=admin_headers)
    cancel_done = await client.post(
        f"{BASE}/jobs/{done['id']}/cancel", json={"reason": "other"}, headers=admin_headers
    )
    assert cancel_done.status_code == 409
    assert "DONE" in cancel_done.json()["detail"]

    cancelled = await new_job(client, admin_headers)
    await client.post(
        f"{BASE}/jobs/{cancelled['id']}/cancel", json={"reason": "other"}, headers=admin_headers
    )
    complete_cancelled = await client.post(
        f"{BASE}/jobs/{cancelled['id']}/complete", headers=admin_headers
    )
    assert complete_cancelled.status_code == 409
    # Статусы не изменились.
    card = (await client.get(f"{BASE}/clients/{done['client_id']}", headers=admin_headers)).json()
    assert card["jobs"][0]["status"] == "DONE"


async def test_unknown_job_is_404_everywhere(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    missing = uuid.uuid4()
    calls: list[tuple[str, str, dict[str, Any]]] = [
        ("POST", f"{BASE}/jobs/{missing}/complete", {}),
        ("POST", f"{BASE}/jobs/{missing}/cancel", {"json": {"reason": "other"}}),
        ("PATCH", f"{BASE}/jobs/{missing}", {"json": {"works_description": "x"}}),
        ("PUT", f"{BASE}/jobs/{missing}/price", {"json": {"price_kopecks": 100}}),
    ]
    for method, url, kwargs in calls:
        assert (
            await client.request(method, url, headers=admin_headers, **kwargs)
        ).status_code == 404, url
    assert (
        await client.post(f"{BASE}/jobs/не-uuid/complete", headers=admin_headers)
    ).status_code == 422


# ------------------------------------------------------------------------------------ описание работ
async def test_master_can_write_works_description_and_edit_problem(
    client: httpx.AsyncClient, admin_headers: dict[str, str], master_headers: dict[str, str]
) -> None:
    job = await new_job(client, admin_headers)
    url = f"{BASE}/jobs/{job['id']}"
    updated = await client.patch(
        url,
        json={
            "works_description": "  Заменены распылители, прочистка  ",
            "problem": "Дымит и троит",
        },
        headers=master_headers,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["works_description"] == "Заменены распылители, прочистка"
    assert updated.json()["problem"] == "Дымит и троит"

    # Присланный null очищает описание работ, но не обязательную проблему.
    cleared = await client.patch(
        url, json={"works_description": None, "problem": None}, headers=master_headers
    )
    assert cleared.json()["works_description"] is None
    assert cleared.json()["problem"] == "Дымит и троит"
    # Поле, которого нет в запросе, не меняется.
    await client.patch(url, json={"works_description": "Запись"}, headers=master_headers)
    kept = await client.patch(url, json={"problem": "Новая проблема"}, headers=master_headers)
    assert kept.json()["works_description"] == "Запись"


async def test_description_can_be_fixed_after_job_is_closed_and_validation(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    job = await new_job(client, admin_headers)
    await client.post(f"{BASE}/jobs/{job['id']}/complete", headers=admin_headers)
    fixed = await client.patch(
        f"{BASE}/jobs/{job['id']}",
        json={"works_description": "Исправил опечатку"},
        headers=admin_headers,
    )
    assert fixed.status_code == 200
    assert fixed.json()["status"] == "DONE"  # статус остался
    for bad in ({"problem": "я"}, {"works_description": "я" * 5001}):
        assert (
            await client.patch(f"{BASE}/jobs/{job['id']}", json=bad, headers=admin_headers)
        ).status_code == 422


async def test_patch_cannot_change_price_or_status(
    client: httpx.AsyncClient, admin_headers: dict[str, str], master_headers: dict[str, str]
) -> None:
    job = await new_job(client, admin_headers)
    response = await client.patch(
        f"{BASE}/jobs/{job['id']}",
        json={"works_description": "Запись", "price_kopecks": 999999, "status": "DONE"},
        headers=master_headers,
    )
    assert response.status_code == 200
    assert response.json()["price_kopecks"] is None  # лишние поля игнорируются
    assert response.json()["status"] == "IN_PROGRESS"


# ------------------------------------------------------------------------------------ сумма
async def test_only_admin_sets_price(
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    master_headers: dict[str, str],
    customer_headers: dict[str, str],
) -> None:
    job = await new_job(client, admin_headers)
    url = f"{BASE}/jobs/{job['id']}/price"
    body = {"price_kopecks": 450_000}
    assert (await client.put(url, json=body)).status_code == 401
    assert (await client.put(url, json=body, headers=customer_headers)).status_code == 403
    assert (await client.put(url, json=body, headers=master_headers)).status_code == 403
    ok = await client.put(url, json=body, headers=admin_headers)
    assert ok.status_code == 200
    assert ok.json()["price_kopecks"] == 450_000


async def test_price_validation_and_diagnostic_price_on_cancelled_job(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    job = await new_job(client, admin_headers)
    url = f"{BASE}/jobs/{job['id']}/price"
    for bad in (
        {"price_kopecks": -1},
        {"price_kopecks": 100_000_001},
        {"price_kopecks": "много"},
        {},
    ):
        assert (await client.put(url, json=bad, headers=admin_headers)).status_code == 422, bad
    assert (
        await client.put(url, json={"price_kopecks": 0}, headers=admin_headers)
    ).status_code == 200

    # Платная диагностика: отменён, причина есть, сумма больше нуля.
    await client.post(
        f"{BASE}/jobs/{job['id']}/cancel", json={"reason": "client_declined"}, headers=admin_headers
    )
    priced = await client.put(url, json={"price_kopecks": 150_000}, headers=admin_headers)
    assert priced.status_code == 200
    assert (priced.json()["status"], priced.json()["price_kopecks"]) == ("CANCELLED", 150_000)


# ------------------------------------------------------------------------------------ заявка закрывается вместе с ремонтом
async def test_closing_job_moves_request_to_done(
    app: FastAPI,
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    master_headers: dict[str, str],
) -> None:
    done_request = await add_request(app, phone="8 916 000-00-01")
    cancelled_request = await add_request(app, phone="8 916 000-00-02")
    done_job = (await accept(client, admin_headers, done_request)).json()["job"]
    cancelled_job = (await accept(client, admin_headers, cancelled_request)).json()["job"]

    async def request_status(request_id: str) -> str:
        found = (await row(app, "SELECT status FROM repair_requests WHERE id = :i", i=request_id))[
            0
        ]
        return str(found)

    assert await request_status(done_request) == "IN_PROGRESS"
    await client.post(f"{BASE}/jobs/{done_job['id']}/complete", headers=master_headers)
    await client.post(
        f"{BASE}/jobs/{cancelled_job['id']}/cancel",
        json={"reason": "not_repairable"},
        headers=master_headers,
    )
    assert await request_status(done_request) == "DONE"
    assert (
        await request_status(cancelled_request) == "DONE"
    )  # отменённый ремонт тоже закрывает заявку


async def test_repeat_close_does_not_touch_request_and_manual_job_has_none(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    request_id = await add_request(app, phone="8 916 000-00-03")
    job = (await accept(client, admin_headers, request_id)).json()["job"]
    await client.post(f"{BASE}/jobs/{job['id']}/complete", headers=admin_headers)
    async with (
        app.state.resources.engine.begin() as conn
    ):  # вручную возвращаем статус, чтобы увидеть, что повтор его не меняет
        await conn.execute(
            text("UPDATE repair_requests SET status = 'IN_PROGRESS' WHERE id = :i"),
            {"i": request_id},
        )
    again = await client.post(f"{BASE}/jobs/{job['id']}/complete", headers=admin_headers)
    assert again.status_code == 200
    assert (await row(app, "SELECT status FROM repair_requests WHERE id = :i", i=request_id))[
        0
    ] == "IN_PROGRESS"

    manual = await new_job(client, admin_headers)  # ремонт без заявки закрывается без ошибок
    assert (
        await client.post(f"{BASE}/jobs/{manual['id']}/complete", headers=admin_headers)
    ).status_code == 200


# ------------------------------------------------------------------------------------ права
async def test_master_can_complete_and_cancel_customer_cannot(
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    master_headers: dict[str, str],
    customer_headers: dict[str, str],
) -> None:
    job = await new_job(client, admin_headers)
    calls: list[tuple[str, str, dict[str, Any]]] = [
        ("PATCH", f"{BASE}/jobs/{job['id']}", {"json": {"works_description": "x"}}),
        ("POST", f"{BASE}/jobs/{job['id']}/complete", {}),
        ("POST", f"{BASE}/jobs/{job['id']}/cancel", {"json": {"reason": "other"}}),
    ]
    for method, url, kwargs in calls:
        assert (await client.request(method, url, **kwargs)).status_code == 401, url
        assert (
            await client.request(method, url, headers=customer_headers, **kwargs)
        ).status_code == 403, url
    assert (
        await client.request("PATCH", calls[0][1], headers=master_headers, **calls[0][2])
    ).status_code == 200
    assert (await client.post(calls[1][1], headers=master_headers)).status_code == 200


async def test_job_status_changes_are_logged_without_personal_data(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    import structlog

    job = await new_job(client, admin_headers)
    with structlog.testing.capture_logs() as logs:
        await client.post(f"{BASE}/jobs/{job['id']}/complete", headers=admin_headers)
    events = [entry for entry in logs if entry["event"] == "repair_job_status_changed"]
    assert len(events) == 1
    assert events[0]["status"] == "DONE"
    assert set(events[0]) >= {"job_id", "client_id", "status"}
    assert "Сергей" not in repr(logs)  # имя клиента в журнал не попадает
