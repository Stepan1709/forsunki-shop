import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_session
from app.core.events import EventSink, get_event_sink
from app.core.idempotency import get_idempotency_key
from app.modules.repair.models import RepairStatus, RequestKind
from app.modules.repair.router import get_repair_service
from app.modules.repair.schemas import PartData, RepairData, RepairRequestOut
from app.modules.repair.service import RepairService
from app.modules.repair_clients.schemas import (
    AcceptIn,
    AcceptOut,
    AccountPage,
    ClientCard,
    ClientCreate,
    ClientPage,
    ClientUpdate,
    ContactOut,
    JobCancel,
    JobCreate,
    JobOut,
    JobPrice,
    JobUpdate,
    RequestPage,
    SearchOut,
)
from app.modules.repair_clients.service import DEFAULT_LIMIT, MAX_LIMIT, RepairClientsService
from app.modules.users.deps import require_admin, require_staff
from app.modules.users.models import User

# Два роутера: проверка роли стоит на всём роутере, а не внутри эндпоинтов, поэтому забыть её нельзя.
# staff: админ и мастер (чтение и работа с ремонтом); admin: только админ (приём заявок, клиенты, суммы).
staff_router = APIRouter(
    prefix="/admin/repair", tags=["repair-staff"], dependencies=[Depends(require_staff)]
)
admin_router = APIRouter(
    prefix="/admin/repair", tags=["repair-admin"], dependencies=[Depends(require_admin)]
)


def get_service(
    session: AsyncSession = Depends(get_session), events: EventSink = Depends(get_event_sink)
) -> RepairClientsService:
    return RepairClientsService(session, events)


# ----------------------------------------------------------------------------------- staff
@staff_router.get("/search", response_model=SearchOut)
async def search(
    q: str = Query(max_length=100, description="телефон, почта или имя (от 3 символов)"),
    service: RepairClientsService = Depends(get_service),
) -> SearchOut:
    """Единый поиск: клиенты, заявки с сайта без ремонта и аккаунты сайта."""
    return await service.search(q)


@staff_router.get("/clients", response_model=ClientPage)
async def list_clients(
    q: str | None = Query(None, max_length=100),
    cursor: str | None = None,
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    service: RepairClientsService = Depends(get_service),
) -> ClientPage:
    return await service.list_clients(q, cursor, limit)


@staff_router.get("/clients/{client_id}", response_model=ClientCard)
async def get_client(
    client_id: uuid.UUID, service: RepairClientsService = Depends(get_service)
) -> ClientCard:
    """Карточка клиента с историей ремонтов (новые сверху)."""
    return await service.get_client(client_id)


@staff_router.get("/requests", response_model=RequestPage)
async def list_requests(
    status: RepairStatus | None = None,
    kind: RequestKind | None = None,
    cursor: str | None = None,
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    service: RepairClientsService = Depends(get_service),
) -> RequestPage:
    """Заявки с сайта (kind: repair или part); у принятой заявки на ремонт есть job_id и client_id."""
    return await service.list_requests(status, kind, cursor, limit)


@staff_router.get("/contacts", response_model=list[ContactOut])
async def find_contacts(
    q: str = Query(max_length=100, description="телефон, почта или имя (от 3 символов)"),
    service: RepairClientsService = Depends(get_service),
) -> list[ContactOut]:
    """Известные данные человека для новой заявки: контакты и автомобили."""
    return await service.contacts(q)


def _created(result: tuple[int, dict[str, Any]]) -> JSONResponse:
    status, payload = result
    headers = {"Idempotent-Replayed": "true"} if status == 200 else {}
    return JSONResponse(payload, status_code=status, headers=headers)


@staff_router.post("/requests/repair", response_model=RepairRequestOut, status_code=201)
async def create_repair_request(
    body: RepairData,
    user: User = Depends(require_staff),
    key: str = Depends(get_idempotency_key),
    service: RepairService = Depends(get_repair_service),
) -> JSONResponse:
    """Заявка на ремонт со слов клиента (позвонил). Повтор с тем же Idempotency-Key вернёт ту же заявку."""
    return _created(await service.create_by_staff(body, key, user))


@staff_router.post("/requests/part", response_model=RepairRequestOut, status_code=201)
async def create_part_request(
    body: PartData,
    user: User = Depends(require_staff),
    key: str = Depends(get_idempotency_key),
    service: RepairService = Depends(get_repair_service),
) -> JSONResponse:
    """Заявка на товар со слов клиента."""
    return _created(await service.create_by_staff(body, key, user))


@staff_router.get("/accounts", response_model=AccountPage)
async def list_accounts(
    q: str | None = Query(None, max_length=100),
    cursor: str | None = None,
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    service: RepairClientsService = Depends(get_service),
) -> AccountPage:
    """Аккаунты сайта (покупатели): контакты, дата регистрации, активность."""
    return await service.list_accounts(q, cursor, limit)


@staff_router.patch("/jobs/{job_id}", response_model=JobOut)
async def update_job(
    job_id: uuid.UUID, body: JobUpdate, service: RepairClientsService = Depends(get_service)
) -> JobOut:
    """Описание работ и проблема (сумму здесь менять нельзя)."""
    return await service.update_job(job_id, body)


@staff_router.post("/jobs/{job_id}/complete", response_model=JobOut)
async def complete_job(
    job_id: uuid.UUID, service: RepairClientsService = Depends(get_service)
) -> JobOut:
    """IN_PROGRESS -> DONE; повтор безопасен."""
    return await service.complete_job(job_id)


@staff_router.post("/jobs/{job_id}/cancel", response_model=JobOut)
async def cancel_job(
    job_id: uuid.UUID, body: JobCancel, service: RepairClientsService = Depends(get_service)
) -> JobOut:
    """IN_PROGRESS -> CANCELLED с причиной; повтор безопасен."""
    return await service.cancel_job(job_id, body)


# ----------------------------------------------------------------------------------- admin
@admin_router.put("/jobs/{job_id}/price", response_model=JobOut)
async def set_job_price(
    job_id: uuid.UUID, body: JobPrice, service: RepairClientsService = Depends(get_service)
) -> JobOut:
    """Сумма ремонта (у отменённого сумма платной диагностики): только администратор."""
    return await service.set_price(job_id, body)


@admin_router.post("/requests/{request_id}/accept", response_model=AcceptOut)
async def accept_request(
    request_id: uuid.UUID,
    body: AcceptIn | None = None,
    user: User = Depends(require_admin),
    service: RepairClientsService = Depends(get_service),
) -> AcceptOut:
    """Принять заявку: клиент (найденный или новый) и ремонт создаются одной транзакцией."""
    return await service.accept_request(request_id, body or AcceptIn(), user)


@admin_router.post("/requests/{request_id}/process", status_code=204)
async def process_part_request(
    request_id: uuid.UUID, service: RepairClientsService = Depends(get_service)
) -> None:
    """Заявка на товар обработана (NEW -> DONE). Для заявки на ремонт 409."""
    await service.process_part_request(request_id)


@admin_router.post("/requests/{request_id}/reject", status_code=204)
async def reject_request(
    request_id: uuid.UUID, service: RepairClientsService = Depends(get_service)
) -> None:
    await service.reject_request(request_id)


@admin_router.post("/clients", response_model=ClientCard, status_code=201)
async def create_client(
    body: ClientCreate,
    user: User = Depends(require_admin),
    service: RepairClientsService = Depends(get_service),
) -> ClientCard:
    """Добавить клиента вручную (позвонил по визитке и т.п.)."""
    return await service.create_client(body, user)


@admin_router.patch("/clients/{client_id}", response_model=ClientCard)
async def update_client(
    client_id: uuid.UUID,
    body: ClientUpdate,
    service: RepairClientsService = Depends(get_service),
) -> ClientCard:
    return await service.update_client(client_id, body)


@admin_router.post("/clients/{client_id}/jobs", response_model=JobOut, status_code=201)
async def create_job(
    client_id: uuid.UUID,
    body: JobCreate,
    user: User = Depends(require_admin),
    service: RepairClientsService = Depends(get_service),
) -> JobOut:
    """Новый ремонт для клиента (без заявки)."""
    return await service.create_job(client_id, body, user)
