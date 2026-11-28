"""Автомобили пользователя: список, добавление, правка, удаление. Каждый видит и меняет только свои."""

import uuid

import structlog
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError
from app.modules.catalog.models import Engine
from app.modules.garage.models import UserVehicle
from app.modules.garage.schemas import VehicleIn

log = structlog.get_logger("garage")


class GarageService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def list(self, user_id: uuid.UUID) -> list[UserVehicle]:
        stmt = (
            select(UserVehicle)
            .where(UserVehicle.user_id == user_id)
            .order_by(UserVehicle.created_at, UserVehicle.id)
        )
        return list((await self._session.execute(stmt)).scalars().unique())

    async def _owned(self, user_id: uuid.UUID, vehicle_id: int) -> UserVehicle:
        stmt = select(UserVehicle).where(
            UserVehicle.id == vehicle_id, UserVehicle.user_id == user_id
        )
        vehicle = (await self._session.execute(stmt)).scalars().unique().one_or_none()
        if vehicle is None:
            # Чужой автомобиль неотличим от несуществующего: защита от перебора идентификаторов (IDOR).
            raise NotFoundError("Автомобиль не найден")
        return vehicle

    async def _check_engine(self, data: VehicleIn) -> tuple[int | None, str | None]:
        """Двигатель из справочника важнее текста: выбранный из справочника хранится без текстовой копии."""
        if data.engine_id is not None:
            if await self._session.get(Engine, data.engine_id) is None:
                raise NotFoundError("Двигатель не найден в справочнике")
            return data.engine_id, None
        return None, data.engine_text

    async def add(self, user_id: uuid.UUID, data: VehicleIn) -> UserVehicle:
        count = (
            await self._session.execute(
                select(func.count(UserVehicle.id)).where(UserVehicle.user_id == user_id)
            )
        ).scalar_one()
        if count >= self._settings.user_vehicles_max:
            raise ConflictError(
                f"Можно сохранить не больше {self._settings.user_vehicles_max} автомобилей"
            )
        engine_id, engine_text = await self._check_engine(data)
        vehicle = UserVehicle(
            user_id=user_id,
            make=data.make,
            model=data.model,
            engine_id=engine_id,
            engine_text=engine_text,
        )
        self._session.add(vehicle)
        await self._session.commit()
        log.info("vehicle_added", user_id=str(user_id), vehicle_id=vehicle.id)
        return await self._owned(user_id, vehicle.id)

    async def update(self, user_id: uuid.UUID, vehicle_id: int, data: VehicleIn) -> UserVehicle:
        vehicle = await self._owned(user_id, vehicle_id)
        engine_id, engine_text = await self._check_engine(data)
        vehicle.make, vehicle.model = data.make, data.model
        vehicle.engine_id, vehicle.engine_text = engine_id, engine_text
        await self._session.commit()
        self._session.expire_all()
        return await self._owned(user_id, vehicle_id)

    async def delete(self, user_id: uuid.UUID, vehicle_id: int) -> None:
        await self._owned(user_id, vehicle_id)
        await self._session.execute(
            delete(UserVehicle).where(UserVehicle.id == vehicle_id, UserVehicle.user_id == user_id)
        )
        await self._session.commit()
        log.info("vehicle_deleted", user_id=str(user_id), vehicle_id=vehicle_id)
