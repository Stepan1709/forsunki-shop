"""Клиенты на ремонт: права, клиенты, заявки (приём и отклонение), поиск, аккаунты."""

import asyncio
import uuid
from typing import Any

import httpx
import pytest
import structlog
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.modules.repair.models import RepairRequest, RepairStatus
from tests.integration.conftest import create_user

BASE = "/admin/repair"


# ------------------------------------------------------------------------------------ вспомогательное
async def add_request(app: FastAPI, **fields: Any) -> str:
    """Заявка с сайта напрямую в БД (через API формы мешал бы лимит заявок с одного адреса)."""
    values: dict[str, Any] = {
        "idempotency_key": uuid.uuid4().hex,
        "request_hash": "h",
        "name": "Иван Петров",
        "phone": "8 916 123-45-67",
        "email": None,
        "vehicle": "Mercedes Sprinter 2.2 CDI",
        "injector": "Bosch 0445110183",
        "description": "Не заводится на холодную",
        **fields,
    }
    async with app.state.resources.session_factory() as session:
        request = RepairRequest(**values)
        session.add(request)
        await session.commit()
        return str(request.id)


async def create_client(
    client: httpx.AsyncClient, headers: dict[str, str], **fields: Any
) -> dict[str, Any]:
    body = {"name": "Сергей Волков", "phone": "+7 903 555-11-22", **fields}
    response = await client.post(f"{BASE}/clients", json=body, headers=headers)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


async def accept(
    client: httpx.AsyncClient, headers: dict[str, str], request_id: str, **edits: Any
) -> httpx.Response:
    return await client.post(f"{BASE}/requests/{request_id}/accept", json=edits, headers=headers)


async def count(app: FastAPI, table: str) -> int:
    async with app.state.resources.engine.connect() as conn:
        return int((await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one())  # noqa: S608


# ------------------------------------------------------------------------------------ права
async def test_staff_endpoints_open_to_admin_and_master_only(
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    master_headers: dict[str, str],
    customer_headers: dict[str, str],
) -> None:
    urls = [
        f"{BASE}/search?q=abc",
        f"{BASE}/clients",
        f"{BASE}/requests",
        f"{BASE}/accounts",
    ]
    for url in urls:
        assert (await client.get(url)).status_code == 401, url
        assert (await client.get(url, headers=customer_headers)).status_code == 403, url
        assert (await client.get(url, headers=master_headers)).status_code == 200, url
        assert (await client.get(url, headers=admin_headers)).status_code == 200, url


async def test_admin_only_endpoints_are_closed_to_master_and_customer(
    app: FastAPI,
    client: httpx.AsyncClient,
    master_headers: dict[str, str],
    customer_headers: dict[str, str],
    admin_headers: dict[str, str],
) -> None:
    existing = await create_client(client, admin_headers)
    request_id = await add_request(app)
    calls: list[tuple[str, str, dict[str, Any]]] = [
        ("POST", f"{BASE}/requests/{request_id}/accept", {"json": {}}),
        ("POST", f"{BASE}/requests/{request_id}/reject", {}),
        ("POST", f"{BASE}/clients", {"json": {"name": "Тест Тестов", "phone": "89161112233"}}),
        ("PATCH", f"{BASE}/clients/{existing['id']}", {"json": {"comment": "x"}}),
        (
            "POST",
            f"{BASE}/clients/{existing['id']}/jobs",
            {"json": {"vehicle": "ВАЗ 2114", "problem": "Дымит"}},
        ),
    ]
    for method, url, kwargs in calls:
        assert (await client.request(method, url, **kwargs)).status_code == 401, (method, url)
        for headers in (master_headers, customer_headers):
            denied = await client.request(method, url, headers=headers, **kwargs)
            assert denied.status_code == 403, (method, url)
    # Ничего не изменилось.
    assert await count(app, "repair_jobs") == 0
    assert await count(app, "repair_clients") == 1


# ------------------------------------------------------------------------------------ клиенты: создание
async def test_manual_client_is_created_with_normalized_phone(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    created = await create_client(
        client, admin_headers, phone=" 8 (916) 123-45-67 ", source_note="визитка", comment="Звонил"
    )
    assert created["source"] == "manual"
    assert created["source_note"] == "визитка"
    assert created["jobs"] == []
    assert created["jobs_count"] == 0
    assert created["has_account"] is False
    async with app.state.resources.engine.connect() as conn:
        row = (await conn.execute(text("SELECT phone, phone_normalized FROM repair_clients"))).one()
    assert tuple(row) == ("8 (916) 123-45-67", "79161234567")  # как ввели и для сравнения


async def test_phone_duplicates_in_different_writings_are_conflicts_with_existing_id(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    first = await create_client(client, admin_headers, phone="8 916 123-45-67")
    for phone in ("+7 (916) 123-45-67", "9161234567", "7-916-123-45-67"):
        response = await client.post(
            f"{BASE}/clients",
            json={"name": "Другой Человек", "phone": phone},
            headers=admin_headers,
        )
        assert response.status_code == 409, phone
        assert first["id"] in response.json()["detail"]  # админ видит, к какому клиенту перейти


async def test_client_without_phone_needs_email_and_email_duplicates_conflict(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    created = await client.post(
        f"{BASE}/clients",
        json={"name": "Только Почта", "email": "Only@Example.com"},
        headers=admin_headers,
    )
    assert created.status_code == 201
    assert created.json()["email"] == "only@example.com"  # в нижнем регистре
    assert created.json()["phone"] is None
    dup = await client.post(
        f"{BASE}/clients",
        json={"name": "Другой", "email": "ONLY@example.com"},
        headers=admin_headers,
    )
    assert dup.status_code == 409


async def test_client_validation(client: httpx.AsyncClient, admin_headers: dict[str, str]) -> None:
    for body in (
        {"name": "Без контактов"},
        {"name": "А", "phone": "89161112233"},
        {"name": "Иван", "phone": "не телефон"},
        {"name": "Иван", "email": "не-почта"},
        {"name": "Иван", "phone": "89161112233", "comment": "я" * 2001},
    ):
        response = await client.post(f"{BASE}/clients", json=body, headers=admin_headers)
        assert response.status_code == 422, body


async def test_client_gets_account_link_when_email_matches_a_user(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    await create_user(app, "buyer@example.com")
    linked = await create_client(client, admin_headers, phone=None, email="Buyer@Example.com")
    assert linked["has_account"] is True
    assert linked["account_email"] == "buyer@example.com"
    other = await create_client(client, admin_headers, name="Без Аккаунта", phone="89160000001")
    assert other["has_account"] is False


# ------------------------------------------------------------------------------------ клиенты: правка
async def test_client_can_be_edited_and_contacts_are_revalidated(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    first = await create_client(client, admin_headers, phone="89161112233", email="a@example.com")
    second = await create_client(client, admin_headers, name="Второй", phone="89162223344")
    url = f"{BASE}/clients/{first['id']}"

    renamed = await client.patch(
        url, json={"name": "Новое Имя", "comment": "Заметка"}, headers=admin_headers
    )
    assert renamed.status_code == 200
    assert (renamed.json()["name"], renamed.json()["comment"]) == ("Новое Имя", "Заметка")

    taken = await client.patch(url, json={"phone": "+7 916 222-33-44"}, headers=admin_headers)
    assert taken.status_code == 409
    assert second["id"] in taken.json()["detail"]

    # Телефон можно убрать, пока есть почта; убрать оба контакта нельзя.
    no_phone = await client.patch(url, json={"phone": None}, headers=admin_headers)
    assert no_phone.status_code == 200
    assert no_phone.json()["phone"] is None
    no_contacts = await client.patch(url, json={"email": None}, headers=admin_headers)
    assert no_contacts.status_code == 422

    # Своё же значение в другом написании не конфликт.
    again = await client.patch(
        f"{BASE}/clients/{second['id']}", json={"phone": "8 (916) 222-33-44"}, headers=admin_headers
    )
    assert again.status_code == 200
    assert (
        await client.patch(f"{BASE}/clients/{uuid.uuid4()}", json={}, headers=admin_headers)
    ).status_code == 404


# ------------------------------------------------------------------------------------ клиенты: списки и карточка
async def test_client_list_search_and_cursor(
    client: httpx.AsyncClient, admin_headers: dict[str, str], master_headers: dict[str, str]
) -> None:
    names = ["Алексей Иванов", "Борис Смирнов", "Виктор Попов", "Георгий Орлов", "Дмитрий Белов"]
    for n, name in enumerate(names):
        await create_client(client, admin_headers, name=name, phone=f"8916000000{n}")

    seen: list[str] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        page = (await client.get(f"{BASE}/clients", params=params, headers=master_headers)).json()
        seen += [i["name"] for i in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert sorted(seen) == sorted(names)  # каждый ровно один раз, без пропусков
    assert len(set(seen)) == len(names)

    by_phone = (
        await client.get(f"{BASE}/clients", params={"q": "9160000002"}, headers=master_headers)
    ).json()
    assert [i["name"] for i in by_phone["items"]] == ["Виктор Попов"]
    by_name = (
        await client.get(f"{BASE}/clients", params={"q": "смир"}, headers=master_headers)
    ).json()
    assert [i["name"] for i in by_name["items"]] == ["Борис Смирнов"]
    assert (
        await client.get(f"{BASE}/clients", params={"q": "ab"}, headers=master_headers)
    ).status_code == 422
    bad = await client.get(f"{BASE}/clients", params={"cursor": "мусор"}, headers=master_headers)
    assert bad.status_code == 422


async def test_client_card_has_history_newest_first_and_list_shows_last_job(
    client: httpx.AsyncClient, admin_headers: dict[str, str], master_headers: dict[str, str]
) -> None:
    created = await create_client(client, admin_headers)
    for vehicle in ("ВАЗ 2114", "Ford Transit", "Renault Duster"):
        job = await client.post(
            f"{BASE}/clients/{created['id']}/jobs",
            json={"vehicle": vehicle, "problem": "Не тянет на подъёме"},
            headers=admin_headers,
        )
        assert job.status_code == 201, job.text
        assert job.json()["status"] == "IN_PROGRESS"
        assert job.json()["repair_request_id"] is None

    card = (await client.get(f"{BASE}/clients/{created['id']}", headers=master_headers)).json()
    assert [j["vehicle"] for j in card["jobs"]] == ["Renault Duster", "Ford Transit", "ВАЗ 2114"]
    assert card["jobs_count"] == 3
    assert card["last_job"]["vehicle"] == "Renault Duster"
    listed = (await client.get(f"{BASE}/clients", headers=master_headers)).json()["items"][0]
    assert (listed["jobs_count"], listed["last_job"]["vehicle"]) == (3, "Renault Duster")
    assert (
        await client.get(f"{BASE}/clients/{uuid.uuid4()}", headers=master_headers)
    ).status_code == 404
    assert (await client.get(f"{BASE}/clients/не-uuid", headers=master_headers)).status_code == 422


async def test_new_job_validation(client: httpx.AsyncClient, admin_headers: dict[str, str]) -> None:
    created = await create_client(client, admin_headers)
    url = f"{BASE}/clients/{created['id']}/jobs"
    for body in ({"vehicle": "А", "problem": "Дымит"}, {"vehicle": "ВАЗ 2114", "problem": "я"}, {}):
        assert (await client.post(url, json=body, headers=admin_headers)).status_code == 422, body
    missing = await client.post(
        f"{BASE}/clients/{uuid.uuid4()}/jobs",
        json={"vehicle": "ВАЗ 2114", "problem": "Дымит"},
        headers=admin_headers,
    )
    assert missing.status_code == 404


# ------------------------------------------------------------------------------------ заявки: приём
async def test_accept_creates_client_and_job_and_moves_request_to_in_progress(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    request_id = await add_request(app)
    response = await accept(client, admin_headers, request_id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["client"]["source"] == "site_request"
    assert body["client"]["name"] == "Иван Петров"
    assert body["client"]["jobs_count"] == 1
    assert body["job"]["status"] == "IN_PROGRESS"
    assert body["job"]["repair_request_id"] == request_id
    assert (body["job"]["vehicle"], body["job"]["problem"]) == (
        "Mercedes Sprinter 2.2 CDI",
        "Не заводится на холодную",
    )
    listed = (await client.get(f"{BASE}/requests", headers=admin_headers)).json()["items"][0]
    assert listed["status"] == "IN_PROGRESS"
    assert listed["job_id"] == body["job"]["id"]
    assert listed["client_id"] == body["client"]["id"]


async def test_second_accept_is_conflict_without_duplicates(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    request_id = await add_request(app)
    first = (await accept(client, admin_headers, request_id)).json()
    again = await accept(client, admin_headers, request_id)
    assert again.status_code == 409
    assert first["job"]["id"] in again.json()["detail"]  # подсказка: ремонт уже создан
    assert await count(app, "repair_jobs") == 1
    assert await count(app, "repair_clients") == 1


async def test_parallel_accepts_create_exactly_one_job(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    request_id = await add_request(app)
    responses = await asyncio.gather(*(accept(client, admin_headers, request_id) for _ in range(6)))
    assert sorted(r.status_code for r in responses) == [200] + [409] * 5
    assert await count(app, "repair_jobs") == 1
    assert await count(app, "repair_clients") == 1


async def test_returning_client_gets_second_job_in_the_same_card(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    first = await add_request(app, phone="8 916 123-45-67", vehicle="Первая машина")
    second = await add_request(app, phone="+7 (916) 123-45-67", vehicle="Вторая машина")
    one = (await accept(client, admin_headers, first)).json()
    two = (await accept(client, admin_headers, second)).json()
    assert one["client"]["id"] == two["client"]["id"]  # тот же человек, телефон в другом написании
    assert two["client"]["jobs_count"] == 2
    assert await count(app, "repair_clients") == 1
    card = (await client.get(f"{BASE}/clients/{one['client']['id']}", headers=admin_headers)).json()
    assert [j["vehicle"] for j in card["jobs"]] == ["Вторая машина", "Первая машина"]


async def test_request_with_email_only_uses_email_to_find_client(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    first = await add_request(app, phone=None, email="mail@example.com")
    second = await add_request(app, phone=None, email="MAIL@example.com")
    one = (await accept(client, admin_headers, first)).json()
    two = (await accept(client, admin_headers, second)).json()
    assert one["client"]["id"] == two["client"]["id"]
    assert one["client"]["phone"] is None
    assert one["client"]["email"] == "mail@example.com"


async def test_edits_in_body_win_over_request_data_and_request_stays_unchanged(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    request_id = await add_request(app, phone="8 916 000-00-01")
    body = (
        await accept(
            client,
            admin_headers,
            request_id,
            name="Пётр Сидоров",
            phone="8 916 000-00-99",
            vehicle="Toyota Hilux",
            injector="Denso 095000",
            problem="Течёт форсунка",
        )
    ).json()
    assert body["client"]["name"] == "Пётр Сидоров"
    assert body["client"]["phone"] == "8 916 000-00-99"
    assert (body["job"]["vehicle"], body["job"]["injector"], body["job"]["problem"]) == (
        "Toyota Hilux",
        "Denso 095000",
        "Течёт форсунка",
    )
    # Исходная заявка сохранила свои данные: меняется только статус.
    page = (await client.get(f"{BASE}/requests", headers=admin_headers)).json()["items"][0]
    assert (page["name"], page["phone"], page["vehicle"]) == (
        "Иван Петров",
        "8 916 000-00-01",
        "Mercedes Sprinter 2.2 CDI",
    )
    assert (
        await accept(client, admin_headers, await add_request(app), name="А")
    ).status_code == 422


async def test_accept_links_account_by_email(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    await create_user(app, "buyer@example.com")
    request_id = await add_request(app, email="Buyer@Example.com")
    body = (await accept(client, admin_headers, request_id)).json()
    assert body["client"]["has_account"] is True
    card = (
        await client.get(f"{BASE}/clients/{body['client']['id']}", headers=admin_headers)
    ).json()
    assert card["account_email"] == "buyer@example.com"


async def test_reject_and_state_conflicts(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    rejected_id = await add_request(app)
    assert (
        await client.post(f"{BASE}/requests/{rejected_id}/reject", headers=admin_headers)
    ).status_code == 204
    assert (
        await client.post(f"{BASE}/requests/{rejected_id}/reject", headers=admin_headers)
    ).status_code == 409
    assert (await accept(client, admin_headers, rejected_id)).status_code == 409
    assert await count(app, "repair_jobs") == 0

    accepted_id = await add_request(app)
    await accept(client, admin_headers, accepted_id)
    assert (
        await client.post(f"{BASE}/requests/{accepted_id}/reject", headers=admin_headers)
    ).status_code == 409

    unknown = uuid.uuid4()
    assert (
        await client.post(f"{BASE}/requests/{unknown}/reject", headers=admin_headers)
    ).status_code == 404
    assert (await accept(client, admin_headers, str(unknown))).status_code == 404
    assert (
        await client.post(f"{BASE}/requests/не-uuid/reject", headers=admin_headers)
    ).status_code == 422

    statuses = {
        r["id"]: r["status"]
        for r in (await client.get(f"{BASE}/requests", headers=admin_headers)).json()["items"]
    }
    assert statuses == {rejected_id: "REJECTED", accepted_id: "IN_PROGRESS"}


async def test_request_list_filter_and_cursor(
    app: FastAPI,
    client: httpx.AsyncClient,
    master_headers: dict[str, str],
    admin_headers: dict[str, str],
) -> None:
    ids = [await add_request(app, name=f"Клиент {n}", phone=f"8916111000{n}") for n in range(5)]
    await accept(client, admin_headers, ids[0])
    seen: list[str] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        page = (await client.get(f"{BASE}/requests", params=params, headers=master_headers)).json()
        seen += [i["id"] for i in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert sorted(seen) == sorted(ids)
    new_only = (
        await client.get(f"{BASE}/requests", params={"status": "NEW"}, headers=master_headers)
    ).json()
    assert len(new_only["items"]) == 4
    assert all(i["job_id"] is None for i in new_only["items"])
    assert (
        await client.get(f"{BASE}/requests", params={"status": "ЧТО-ТО"}, headers=master_headers)
    ).status_code == 422


# ------------------------------------------------------------------------------------ аккаунты
async def test_accounts_list_shows_customers_only_with_search_and_cursor(
    app: FastAPI,
    client: httpx.AsyncClient,
    master_headers: dict[str, str],
    admin_headers: dict[str, str],
) -> None:
    for n in range(3):
        await create_user(app, f"user{n}@example.com")
    page = (
        await client.get(f"{BASE}/accounts", params={"limit": 2}, headers=master_headers)
    ).json()
    assert len(page["items"]) == 2
    assert set(page["items"][0]) == {
        "id",
        "email",
        "created_at",
        "is_active",
        "name",
        "phone",
    }  # ни паролей, ни заказов
    rest = (
        await client.get(
            f"{BASE}/accounts",
            params={"limit": 2, "cursor": page["next_cursor"]},
            headers=master_headers,
        )
    ).json()
    emails = [i["email"] for i in page["items"] + rest["items"]]
    assert sorted(emails) == ["user0@example.com", "user1@example.com", "user2@example.com"]
    assert "admin@example.com" not in emails  # администраторы и мастера не «аккаунты покупателей»
    assert "master@example.com" not in emails

    found = (
        await client.get(f"{BASE}/accounts", params={"q": "USER1"}, headers=master_headers)
    ).json()
    assert [i["email"] for i in found["items"]] == ["user1@example.com"]


# ------------------------------------------------------------------------------------ единый поиск
async def test_search_finds_clients_unaccepted_requests_and_accounts(
    app: FastAPI,
    client: httpx.AsyncClient,
    master_headers: dict[str, str],
    admin_headers: dict[str, str],
) -> None:
    await create_user(app, "ivan.petrov@example.com")
    known = await create_client(client, admin_headers, name="Иван Петров", phone="8 916 123-45-67")
    await add_request(
        app, name="Иван Петров", phone="8 (916) 123-45-67", email="ivan.petrov@example.com"
    )
    accepted = await add_request(app, name="Принятый Клиент", phone="8 916 123-99-99")
    await accept(client, admin_headers, accepted)

    async def search(q: str) -> dict[str, Any]:
        response = await client.get(f"{BASE}/search", params={"q": q}, headers=master_headers)
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    by_phone = await search("916 123-45")  # фрагмент телефона в любом написании
    assert [c["id"] for c in by_phone["clients"]] == [known["id"]] + [
        c["id"] for c in by_phone["clients"][1:]
    ]
    assert known["id"] in [c["id"] for c in by_phone["clients"]]
    assert [r["name"] for r in by_phone["requests"]] == [
        "Иван Петров"
    ]  # принятая заявка не показывается
    assert by_phone["accounts"] == []  # в профиле этого номера нет

    full = await search("+7 916 123 45 67")  # полный номер
    assert known["id"] in [c["id"] for c in full["clients"]]
    assert [r["name"] for r in full["requests"]] == ["Иван Петров"]

    by_email = await search("ivan.petrov@")
    assert [a["email"] for a in by_email["accounts"]] == ["ivan.petrov@example.com"]
    assert [r["email"] for r in by_email["requests"]] == ["ivan.petrov@example.com"]
    assert by_email["clients"] == []  # у клиента из учёта почты нет

    by_name = await search("петров")
    assert known["id"] in [c["id"] for c in by_name["clients"]]
    assert len(by_name["requests"]) == 1
    assert by_name["accounts"] == []

    assert (
        await client.get(f"{BASE}/search", params={"q": "ab"}, headers=master_headers)
    ).status_code == 422
    assert (await client.get(f"{BASE}/search", headers=master_headers)).status_code == 422


async def test_search_ignores_wildcards_in_query(
    client: httpx.AsyncClient, admin_headers: dict[str, str], master_headers: dict[str, str]
) -> None:
    await create_client(client, admin_headers, name="Иван Петров")
    page = (await client.get(f"{BASE}/clients", params={"q": "%%%"}, headers=master_headers)).json()
    assert page["items"] == []  # «%» ищется буквально, а не как «любой текст»


# ------------------------------------------------------------------------------------ данные и журнал
async def test_database_constraints_protect_clients_and_jobs(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    created = await create_client(client, admin_headers)
    job = (
        await client.post(
            f"{BASE}/clients/{created['id']}/jobs",
            json={"vehicle": "ВАЗ 2114", "problem": "Дымит"},
            headers=admin_headers,
        )
    ).json()

    async def run(sql: str, **params: Any) -> None:
        async with app.state.resources.engine.begin() as conn:
            await conn.execute(text(sql), params)

    with pytest.raises(IntegrityError):  # отмена без причины
        await run("UPDATE repair_jobs SET status = 'CANCELLED' WHERE id = :id", id=job["id"])
    with pytest.raises(IntegrityError):  # причина у неотменённого
        await run("UPDATE repair_jobs SET cancel_reason = 'other' WHERE id = :id", id=job["id"])
    with pytest.raises(IntegrityError):  # отрицательная сумма
        await run("UPDATE repair_jobs SET price_kopecks = -1 WHERE id = :id", id=job["id"])
    with pytest.raises(IntegrityError):  # клиент без контактов
        await run(
            "UPDATE repair_clients SET phone_normalized = NULL, email = NULL WHERE id = :id",
            id=created["id"],
        )
    with pytest.raises(IntegrityError):  # клиента с историей ремонтов удалить нельзя
        await run("DELETE FROM repair_clients WHERE id = :id", id=created["id"])
    # Корректная отмена допустима.
    await run(
        "UPDATE repair_jobs SET status = 'CANCELLED', cancel_reason = 'client_declined', price_kopecks = 150000 WHERE id = :id",
        id=job["id"],
    )


async def test_personal_data_does_not_reach_logs(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    request_id = await add_request(
        app, name="Уникальный Секретов", phone="8 916 777-66-55", email="secret@example.com"
    )
    with structlog.testing.capture_logs() as logs:
        await accept(client, admin_headers, request_id)
        await create_client(client, admin_headers, name="Другой Секретов", phone="8 916 777-66-56")
    dumped = repr(logs)
    for secret in ("Секретов", "777-66-5", "secret@example.com"):
        assert secret not in dumped, secret
    events = {entry["event"] for entry in logs}
    assert {"repair_request_accepted", "repair_client_created"} <= events


async def test_requests_table_enum_is_untouched(app: FastAPI) -> None:
    """Заявки по-прежнему получают статус NEW: модуль клиентов таблицу заявок не меняет."""
    request_id = await add_request(app)
    async with app.state.resources.engine.connect() as conn:
        status = (
            await conn.execute(
                text("SELECT status FROM repair_requests WHERE id = :i"), {"i": request_id}
            )
        ).scalar_one()
    assert status == RepairStatus.NEW.value
