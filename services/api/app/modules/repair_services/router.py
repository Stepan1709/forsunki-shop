from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import Cache
from app.core.deps import get_cache, get_session
from app.core.ordering import MoveDirection
from app.modules.repair_services.schemas import (
    ServiceAdminOut,
    ServiceIn,
    ServiceOut,
    ServiceUpdate,
)
from app.modules.repair_services.service import RepairServicesService
from app.modules.users.deps import require_admin

# Публичная часть: таблица цен на странице «Ремонт» открыта всем.
router = APIRouter(prefix="/repair-services", tags=["repair"])

# Админская часть закрыта ролью admin на уровне роутера: забыть проверку в отдельном эндпоинте нельзя.
admin_router = APIRouter(
    prefix="/admin/repair-services", tags=["admin"], dependencies=[Depends(require_admin)]
)


def get_service(
    session: AsyncSession = Depends(get_session), cache: Cache = Depends(get_cache)
) -> RepairServicesService:
    return RepairServicesService(session, cache)


@router.get("", response_model=list[ServiceOut])
async def list_services(service: RepairServicesService = Depends(get_service)) -> list[ServiceOut]:
    return await service.public()


@admin_router.get("", response_model=list[ServiceAdminOut])
async def admin_list(
    service: RepairServicesService = Depends(get_service),
) -> list[ServiceAdminOut]:
    return await service.admin_list()


@admin_router.post("", response_model=ServiceAdminOut, status_code=201)
async def create_service(
    body: ServiceIn, service: RepairServicesService = Depends(get_service)
) -> ServiceAdminOut:
    return await service.create(body)


@admin_router.patch("/{service_id}", response_model=ServiceAdminOut)
async def update_service(
    service_id: int, body: ServiceUpdate, service: RepairServicesService = Depends(get_service)
) -> ServiceAdminOut:
    return await service.update(service_id, body)


@admin_router.delete("/{service_id}", status_code=204)
async def delete_service(
    service_id: int, service: RepairServicesService = Depends(get_service)
) -> None:
    await service.delete(service_id)


@admin_router.post("/{service_id}/move", status_code=204)
async def move_service(
    service_id: int,
    direction: MoveDirection,
    service: RepairServicesService = Depends(get_service),
) -> None:
    """Сдвигает услугу вверх или вниз (`direction=up|down`); на краю списка ничего не меняется."""
    await service.move(service_id, direction)
