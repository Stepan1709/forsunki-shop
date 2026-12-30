"""Услуги ремонта: публичный список с кешем и администраторские правки."""

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import Cache
from app.core.errors import NotFoundError
from app.core.ordering import MoveDirection, swap_with_neighbour
from app.modules.repair_services.models import RepairService
from app.modules.repair_services.schemas import (
    ServiceAdminOut,
    ServiceIn,
    ServiceOut,
    ServiceUpdate,
)

log = structlog.get_logger("repair_services")

CACHE_KEY = "repair:services"
CACHE_TTL = 300


def _admin(item: RepairService) -> ServiceAdminOut:
    return ServiceAdminOut(id=item.id, title=item.title, price=item.price, position=item.position)


class RepairServicesService:
    def __init__(self, session: AsyncSession, cache: Cache) -> None:
        self._session = session
        self._cache = cache

    async def _all(self) -> list[RepairService]:
        stmt = select(RepairService).order_by(RepairService.position, RepairService.id)
        return list((await self._session.execute(stmt)).scalars())

    async def public(self) -> list[ServiceOut]:
        async def load() -> list[dict[str, object]]:
            return [
                ServiceOut(id=i.id, title=i.title, price=i.price).model_dump()
                for i in await self._all()
            ]

        data, _ = await self._cache.get_or_load(CACHE_KEY, CACHE_TTL, load)
        return [ServiceOut(**row) for row in data]

    async def admin_list(self) -> list[ServiceAdminOut]:
        return [_admin(i) for i in await self._all()]

    async def create(self, data: ServiceIn) -> ServiceAdminOut:
        current = (
            await self._session.execute(select(func.max(RepairService.position)))
        ).scalar_one()
        item = RepairService(title=data.title, price=data.price, position=(current or 0) + 1)
        self._session.add(item)
        await self._commit()
        log.info("repair_service_created", service_id=item.id)
        return _admin(item)

    async def update(self, service_id: int, data: ServiceUpdate) -> ServiceAdminOut:
        item = await self._get(service_id)
        changes = data.model_dump(exclude_unset=True)
        for field, value in changes.items():
            if value is not None:  # null означает «не менять»
                setattr(item, field, value)
        await self._commit()
        log.info("repair_service_updated", service_id=service_id, fields=sorted(changes))
        return _admin(item)

    async def delete(self, service_id: int) -> None:
        item = await self._get(service_id)
        await self._session.delete(item)
        await self._commit()
        log.info("repair_service_deleted", service_id=service_id)

    async def move(self, service_id: int, direction: MoveDirection) -> None:
        """Меняет услугу местами с соседней. На краю списка ничего не происходит (не ошибка)."""
        items = await self._all()
        if not any(i.id == service_id for i in items):
            raise NotFoundError("Услуга не найдена")
        if not swap_with_neighbour(items, service_id, direction):
            return
        await self._commit()
        log.info("repair_service_moved", service_id=service_id, direction=direction)

    async def _get(self, service_id: int) -> RepairService:
        item = await self._session.get(RepairService, service_id)
        if item is None:
            raise NotFoundError("Услуга не найдена")
        return item

    async def _commit(self) -> None:
        await self._session.commit()
        # Сброс после commit: иначе параллельный запрос мог бы снова положить в кеш старый список.
        await self._cache.delete(CACHE_KEY)
