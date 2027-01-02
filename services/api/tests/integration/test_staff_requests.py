"""Контакты в профиле и заявки, которые сотрудник записывает со слов клиента."""

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, text

from app.core.outbox import OutboxMessage
from app.modules.repair.models import RepairRequest
from tests.integration.conftest import create_user

BASE = "/admin/repair"
REPAIR = {
    "name": "Пётр Сидоров",
    "phone": "8 921 000-11-22",
    "vehicle": "ГАЗель Next, Cummins ISF",
    "description": "Течёт",
}
PART = {"name": "Пётр", "email": "petr@example.com", "part_article": "0445110183", "quantity": 4}


def key() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4())}


async def contacts(
    client: httpx.AsyncClient, headers: dict[str, str], q: str
) -> list[dict[str, Any]]:
    response = await client.get(f"{BASE}/contacts", params={"q": q}, headers=headers)
    assert response.status_code == 200, response.text
    found: list[dict[str, Any]] = response.json()
    return found


# ------------------------------------------------------------------------------------ профиль
async def test_profile_keeps_name_and_phone(
    client: httpx.AsyncClient, customer_headers: dict[str, str]
) -> None:
    me = (await client.get("/users/me", headers=customer_headers)).json()
    assert (me["name"], me["phone"]) == (None, None)
    body = {"name": " Анна ", "phone": "+7 (921) 000-11-22"}
    saved = await client.patch("/users/me", json=body, headers=customer_headers)
    assert (saved.json()["name"], saved.json()["phone"]) == ("Анна", "+7 (921) 000-11-22")
    # Присланное пустым очищается, неприсланное остаётся.
    await client.patch("/users/me", json={"phone": ""}, headers=customer_headers)
    me = (await client.get("/users/me", headers=customer_headers)).json()
    assert (me["name"], me["phone"]) == ("Анна", None)


@pytest.mark.parametrize("phone", ["позвоните мне", "------", "1" * 30])
async def test_profile_rejects_bad_phone(
    client: httpx.AsyncClient, customer_headers: dict[str, str], phone: str
) -> None:
    response = await client.patch("/users/me", json={"phone": phone}, headers=customer_headers)
    assert response.status_code == 422


async def test_profile_cannot_change_role_or_email(
    client: httpx.AsyncClient, customer_headers: dict[str, str]
) -> None:
    body = {"role": "admin", "email": "new@example.com", "name": "Анна"}
    me = (await client.patch("/users/me", json=body, headers=customer_headers)).json()
    assert (me["role"], me["email"]) == ("customer", "buyer@example.com")


# ------------------------------------------------------------------------------------ подсказка контактов
async def test_account_is_found_by_phone_in_any_form_and_by_email(
    client: httpx.AsyncClient, customer_headers: dict[str, str], master_headers: dict[str, str]
) -> None:
    body = {"name": "Анна", "phone": "+7 921 000-11-22"}
    await client.patch("/users/me", json=body, headers=customer_headers)
    car = {"make": "BMW", "model": "X5", "engine_text": "N57"}
    assert (await client.post("/garage", json=car, headers=customer_headers)).status_code == 201
    for q in ("89210001122", "9210001122", "buyer@example.com", "Анна"):
        [found] = await contacts(client, master_headers, q)
        assert found["email"] == "buyer@example.com"
        assert (found["name"], found["phone"]) == ("Анна", "+7 921 000-11-22")
        assert found["vehicles"] == ["BMW X5 (N57)"]
        assert found["has_account"] is True


async def test_client_and_account_with_one_email_are_one_person(
    client: httpx.AsyncClient, admin_headers: dict[str, str], customer_headers: dict[str, str]
) -> None:
    body = {"name": "Анна Петровна", "email": "buyer@example.com"}
    created = await client.post(f"{BASE}/clients", json=body, headers=admin_headers)
    job = {"vehicle": "MAN TGX", "problem": "Не заводится"}
    jobs = f"{BASE}/clients/{created.json()['id']}/jobs"
    assert (await client.post(jobs, json=job, headers=admin_headers)).status_code == 201
    await client.patch("/users/me", json={"phone": "89210001122"}, headers=customer_headers)
    [found] = await contacts(client, admin_headers, "buyer@example.com")
    assert found["name"] == "Анна Петровна"
    assert found["phone"] == "89210001122"  # у клиента телефона не было, взят из профиля
    assert found["vehicles"] == ["MAN TGX"]


async def test_same_phone_alone_does_not_join_people(
    client: httpx.AsyncClient, admin_headers: dict[str, str], customer_headers: dict[str, str]
) -> None:
    """Телефон в профиле не подтверждён: чужой номер не должен подставить чужую почту."""
    body = {"name": "Иван", "phone": "89210001122"}
    await client.post(f"{BASE}/clients", json=body, headers=admin_headers)
    await client.patch("/users/me", json={"phone": "89210001122"}, headers=customer_headers)
    found = await contacts(client, admin_headers, "89210001122")
    assert [(p["name"], p["email"]) for p in found] == [
        ("Иван", None),
        (None, "buyer@example.com"),
    ]


async def test_short_query_and_customer_are_rejected(
    client: httpx.AsyncClient, admin_headers: dict[str, str], customer_headers: dict[str, str]
) -> None:
    for headers, status in ((admin_headers, 422), (customer_headers, 403)):
        response = await client.get(f"{BASE}/contacts", params={"q": "12"}, headers=headers)
        assert response.status_code == status


# ------------------------------------------------------------------------------------ заявка сотрудника
async def test_staff_creates_both_kinds(
    app: FastAPI, client: httpx.AsyncClient, master_headers: dict[str, str]
) -> None:
    for kind, body in (("repair", REPAIR), ("part", PART)):
        headers = {**master_headers, **key()}
        url = f"{BASE}/requests/{kind}"
        first = await client.post(url, json=body, headers=headers)
        assert first.status_code == 201, first.text
        again = await client.post(url, json=body, headers=headers)  # двойное нажатие
        assert (again.status_code, again.json()["id"]) == (200, first.json()["id"])
    listed = (await client.get(f"{BASE}/requests", headers=master_headers)).json()["items"]
    assert sorted(r["kind"] for r in listed) == ["part", "repair"]
    assert all(r["by_staff"] and r["status"] == "NEW" for r in listed)
    async with app.state.resources.session_factory() as session:
        rows = list(await session.scalars(select(RepairRequest)))
        assert all(r.consent_at is None for r in rows)  # галочку клиент не ставил
        events = await session.scalars(
            select(OutboxMessage).where(OutboxMessage.routing_key == "repair.requested")
        )
        assert {e.payload["created_by"] for e in events} == {str(rows[0].created_by)}


async def test_staff_requests_have_no_address_limit(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    for _ in range(12):
        response = await client.post(
            f"{BASE}/requests/repair", json=REPAIR, headers={**admin_headers, **key()}
        )
        assert response.status_code == 201


async def test_customer_and_incomplete_data_are_rejected(
    client: httpx.AsyncClient, admin_headers: dict[str, str], customer_headers: dict[str, str]
) -> None:
    url = f"{BASE}/requests/repair"
    denied = await client.post(url, json=REPAIR, headers={**customer_headers, **key()})
    assert denied.status_code == 403
    no_contact = {**REPAIR, "phone": None}
    bad = await client.post(url, json=no_contact, headers={**admin_headers, **key()})
    assert bad.status_code == 422


async def test_accepted_staff_request_makes_a_manual_client(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    headers = {**admin_headers, **key()}
    made = await client.post(f"{BASE}/requests/repair", json=REPAIR, headers=headers)
    url = f"{BASE}/requests/{made.json()['id']}/accept"
    accepted = (await client.post(url, json={}, headers=admin_headers)).json()
    assert accepted["client"]["source"] == "manual"
    assert accepted["job"]["problem"] == "Течёт"


async def test_request_stays_when_its_author_is_deleted(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    author, headers = await create_user(app, "temp@example.com", "master")
    await client.post(f"{BASE}/requests/repair", json=REPAIR, headers={**headers, **key()})
    async with app.state.resources.engine.begin() as conn:
        await conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": author})
        left = await conn.execute(text("SELECT created_by FROM repair_requests"))
        assert left.all() == [(None,)]
