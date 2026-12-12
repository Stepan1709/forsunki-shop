"""Заявки на товар: приём, защита, статусы, список с фильтром типа, письма."""

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from app.core.config import Settings
from app.modules.repair.models import RepairRequest, RepairStatus, RequestKind
from app.worker.notification_handlers import make_repair_mail_handler
from tests.integration.conftest import Mailbox
from tests.integration.test_messaging import Harness, make_spec, send
from tests.integration.test_notifications import (
    REPAIR_BODY,
    repair_headers,
    smtp,
    wait_for_mail,
)
from tests.integration.test_repair_clients import BASE, accept, add_request

PART_BODY: dict[str, Any] = {
    "name": "Пётр Сидоров",
    "phone": "+7 900 111-22-33",
    "email": "petr@example.com",
    "part_article": "0 445 110 183",
    "part_manufacturer": "Bosch",
    "part_name": "Форсунка Common Rail",
    "quantity": 4,
    "comment": "Нужны четыре штуки одной партии.",
    "consent": True,
}


async def submit(
    client: httpx.AsyncClient, body: dict[str, Any], key: str | None = None
) -> httpx.Response:
    return await client.post("/part-requests", json=body, headers=repair_headers(key))


# ------------------------------------------------------------------------------------ приём
async def test_part_request_is_saved_with_kind_and_event(
    app: FastAPI, client: httpx.AsyncClient, catalog: dict[str, int]
) -> None:
    body = {**PART_BODY, "injector_id": catalog["bosch_new"]}
    response = await submit(client, body)
    assert response.status_code == 201
    assert response.json()["status"] == "NEW"
    async with app.state.resources.session_factory() as session:
        saved = (await session.execute(select(RepairRequest))).scalar_one()
    assert saved.kind == RequestKind.PART
    assert saved.quantity == 4
    assert saved.injector_id == catalog["bosch_new"]
    assert (saved.part_article, saved.part_manufacturer) == ("0 445 110 183", "Bosch")
    assert saved.description == "Нужны четыре штуки одной партии."
    assert saved.vehicle is None


async def test_old_repair_requests_keep_the_repair_kind(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    await client.post("/repair-requests", json=REPAIR_BODY, headers=repair_headers())
    async with app.state.resources.session_factory() as session:
        assert (
            await session.execute(select(RepairRequest.kind))
        ).scalar_one() == RequestKind.REPAIR


async def test_repeat_with_same_key_returns_same_request(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    key = str(uuid.uuid4())
    first = await submit(client, PART_BODY, key)
    second = await submit(client, PART_BODY, key)
    assert (first.status_code, second.status_code) == (201, 200)
    assert first.json()["id"] == second.json()["id"]
    assert second.headers["Idempotent-Replayed"] == "true"


async def test_same_key_for_other_part_is_rejected(client: httpx.AsyncClient) -> None:
    key = str(uuid.uuid4())
    await submit(client, PART_BODY, key)
    response = await submit(client, {**PART_BODY, "quantity": 5}, key)
    assert response.status_code == 422


async def test_request_without_injector_id_is_free_text(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    body = {k: v for k, v in PART_BODY.items() if k not in ("part_article", "part_manufacturer")}
    assert (await submit(client, body)).status_code == 201


@pytest.mark.parametrize(
    "patch",
    [
        {"quantity": None},
        {"quantity": 0},
        {"quantity": 1000},
        {"part_article": None, "part_manufacturer": None, "part_name": None},
        {"phone": None, "email": None},
        {"name": "А"},
        {"email": "not-an-email"},
    ],
)
async def test_invalid_part_request_is_rejected(
    client: httpx.AsyncClient, patch: dict[str, Any]
) -> None:
    body = {**PART_BODY, **patch}
    if patch.get("quantity", 1) is None:
        del body["quantity"]
    assert (await submit(client, body)).status_code == 422


async def test_quantity_may_exceed_stock(
    client: httpx.AsyncClient, catalog: dict[str, int]
) -> None:
    body = {**PART_BODY, "injector_id": catalog["bosch_new"], "quantity": 50}  # на складе 5
    assert (await submit(client, body)).status_code == 201


async def test_hidden_or_unknown_injector_is_not_found(
    app: FastAPI, client: httpx.AsyncClient, catalog: dict[str, int]
) -> None:
    for injector_id in (catalog["hidden"], 999_999):
        response = await submit(client, {**PART_BODY, "injector_id": injector_id})
        assert response.status_code == 404
    async with app.state.resources.session_factory() as session:
        assert (await session.execute(select(RepairRequest))).first() is None


async def test_honeypot_part_request_is_not_saved(app: FastAPI, client: httpx.AsyncClient) -> None:
    response = await submit(client, {**PART_BODY, "website": "http://spam"})
    assert response.status_code == 201  # бот не должен заметить, что его отсекли
    async with app.state.resources.session_factory() as session:
        assert (await session.execute(select(RepairRequest))).first() is None


async def test_part_requests_share_the_ip_limit_with_repair(client: httpx.AsyncClient) -> None:
    codes = [(await submit(client, PART_BODY)).status_code for _ in range(6)]
    assert codes == [201] * 5 + [429]


# ------------------------------------------------------------------------------------ админка
async def add_part(app: FastAPI, **fields: Any) -> str:
    values: dict[str, Any] = {
        "kind": RequestKind.PART,
        "vehicle": None,
        "injector": None,
        "description": None,
        "quantity": 2,
        "part_article": "095000-5550",
        "part_name": "Denso",
        **fields,
    }
    return await add_request(app, **values)


async def test_list_filters_by_kind(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    repair_id = await add_request(app)
    part_id = await add_part(app)

    async def ids(kind: str | None) -> set[str]:
        params = {"kind": kind} if kind else {}
        response = await client.get(f"{BASE}/requests", params=params, headers=admin_headers)
        assert response.status_code == 200
        return {item["id"] for item in response.json()["items"]}

    assert await ids(None) == {repair_id, part_id}
    assert await ids("repair") == {repair_id}
    assert await ids("part") == {part_id}
    item = next(
        i
        for i in (await client.get(f"{BASE}/requests", headers=admin_headers)).json()["items"]
        if i["id"] == part_id
    )
    assert (item["kind"], item["quantity"], item["part_article"]) == ("part", 2, "095000-5550")


async def test_part_request_cannot_become_a_repair(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    part_id = await add_part(app)
    response = await accept(client, admin_headers, part_id)
    assert response.status_code == 409
    async with app.state.resources.session_factory() as session:
        saved = await session.get(RepairRequest, uuid.UUID(part_id))
        assert saved is not None
        assert saved.status == RepairStatus.NEW  # статус не тронут


async def test_part_request_is_processed_once(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    part_id = await add_part(app)
    url = f"{BASE}/requests/{part_id}/process"
    assert (await client.post(url, headers=admin_headers)).status_code == 204
    assert (await client.post(url, headers=admin_headers)).status_code == 409
    async with app.state.resources.session_factory() as session:
        saved = await session.get(RepairRequest, uuid.UUID(part_id))
        assert saved is not None
        assert saved.status == RepairStatus.DONE


async def test_repair_request_cannot_be_marked_processed(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    repair_id = await add_request(app)
    response = await client.post(f"{BASE}/requests/{repair_id}/process", headers=admin_headers)
    assert response.status_code == 409


async def test_part_request_can_be_rejected_and_processing_needs_admin(
    app: FastAPI,
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    master_headers: dict[str, str],
) -> None:
    part_id = await add_part(app)
    url = f"{BASE}/requests/{part_id}"
    assert (await client.post(f"{url}/process", headers=master_headers)).status_code == 403
    assert (await client.post(f"{url}/reject", headers=admin_headers)).status_code == 204


async def test_unknown_request_to_process_is_404(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    url = f"{BASE}/requests/{uuid.uuid4()}/process"
    assert (await client.post(url, headers=admin_headers)).status_code == 404


async def test_part_requests_are_not_offered_in_client_search(
    app: FastAPI, client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    await add_part(app, name="Уникальный Покупатель")
    response = await client.get(f"{BASE}/search", params={"q": "Уникальный"}, headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["requests"] == []


# ------------------------------------------------------------------------------------ письма
async def test_part_emails_say_part_request(
    app: FastAPI,
    client: httpx.AsyncClient,
    harness: Harness,
    publisher: Any,
    infra_settings: Settings,
    mailbox: Mailbox,
) -> None:
    request_id = str((await submit(client, PART_BODY)).json()["id"])
    master_spec, customer_spec = make_spec(), make_spec()
    master = make_repair_mail_handler(infra_settings, smtp(infra_settings), to_master=True)
    customer = make_repair_mail_handler(infra_settings, smtp(infra_settings), to_master=False)
    async with harness.running(master_spec, master), harness.running(customer_spec, customer):
        await send(publisher, master_spec, {"request_id": request_id})
        await send(publisher, customer_spec, {"request_id": request_id})
        to_master = await wait_for_mail(mailbox, infra_settings.repair_notify_email)
        to_customer = await wait_for_mail(mailbox, "petr@example.com")
    assert "Заявка на товар" in to_master[0]["Subject"]
    master_text = mailbox.full(to_master[0]["ID"])["Text"]
    assert "Количество: 4" in master_text
    assert "0 445 110 183" in master_text
    assert "Нужны четыре штуки" in master_text
    assert "Заявка на товар" in to_customer[0]["Subject"]
    customer_text = mailbox.full(to_customer[0]["ID"])["Text"]
    assert "4 шт." in customer_text
    assert "ремонт" not in customer_text.lower()
