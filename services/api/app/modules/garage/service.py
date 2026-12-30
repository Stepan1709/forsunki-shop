"""Автомобили пользователя: список, добавление, правка, удаление. Каждый видит и меняет только свои."""

import uuid
from typing import Any

import structlog
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, NotFoundError
from app.modules.catalog.models import Engine
from app.modules.garage.models import UserVehicle
from app.modules.garage.schemas import VehicleIn
from app.modules.users.models import User
from app.modules.vehicles.models import VehicleModel
from app.modules.vehicles.schemas import EnginePartsOut
from app.modules.vehicles.service import VehicleService, model_title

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

    async def _model_fields(self, data: VehicleIn) -> dict[str, Any]:
        """Марка и модель: у выбранной из справочника названия берутся оттуда, а не из запроса."""
        if data.vehicle_model_id is None:
            return {"vehicle_model_id": None, "make": data.make, "model": data.model}
        model = await self._session.get(VehicleModel, data.vehicle_model_id)
        if model is None:
            raise NotFoundError("Модель не найдена в справочнике")
        return {"vehicle_model_id": model.id, "make": model.make, "model": model_title(model)[:60]}

    async def _check_engine(self, data: VehicleIn) -> tuple[int | None, str | None]:
        """Двигатель из справочника важнее текста: выбранный из справочника хранится без текстовой копии."""
        if data.engine_id is not None:
            if await self._session.get(Engine, data.engine_id) is None:
                raise NotFoundError("Двигатель не найден в справочнике")
            return data.engine_id, None
        return None, data.engine_text

    async def add(self, user_id: uuid.UUID, data: VehicleIn) -> UserVehicle:
        # Строка пользователя блокируется до конца транзакции: параллельные добавления не обойдут лимит.
        await self._session.execute(select(User.id).where(User.id == user_id).with_for_update())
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
            **await self._model_fields(data),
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
        for name, value in (await self._model_fields(data)).items():
            setattr(vehicle, name, value)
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

    async def parts(self, user_id: uuid.UUID, vehicle_id: int) -> EnginePartsOut:
        """Детали топливной системы для своего автомобиля; двигатель должен быть из справочника."""
        vehicle = await self._owned(user_id, vehicle_id)
        if vehicle.engine_id is None:
            raise NotFoundError("У автомобиля не выбран двигатель из справочника")
        model = None
        if vehicle.vehicle_model_id is not None:
            model = await self._session.get(VehicleModel, vehicle.vehicle_model_id)
        return await VehicleService(self._session).parts(vehicle.engine_id, model)
