from collections.abc import Collection

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.catalog.models import Engine, Injector
from app.modules.vehicles.models import (
    EnginePart,
    PartCrossNumber,
    VehicleModel,
    VehicleModelEngine,
)
from app.modules.vehicles.numbers import LOW


class VehicleRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def makes(self) -> list[str]:
        stmt = select(VehicleModel.make).distinct().order_by(VehicleModel.make)
        return list((await self._session.execute(stmt)).scalars())

    async def models(self, make: str) -> list[VehicleModel]:
        stmt = (
            select(VehicleModel)
            .where(VehicleModel.make == make)
            .order_by(VehicleModel.model, VehicleModel.year_from, VehicleModel.id)
        )
        return list((await self._session.execute(stmt)).scalars())

    async def get_model(self, model_id: int) -> VehicleModel | None:
        return await self._session.get(VehicleModel, model_id)

    async def get_engine(self, engine_id: int) -> Engine | None:
        return await self._session.get(Engine, engine_id)

    async def model_engines(self, model_id: int) -> list[tuple[int, str, str]]:
        """Тройки (id двигателя, название, модификация) по порядку названий."""
        stmt = (
            select(Engine.id, Engine.name, VehicleModelEngine.trade_name)
            .join(VehicleModelEngine, VehicleModelEngine.engine_id == Engine.id)
            .where(
                VehicleModelEngine.vehicle_model_id == model_id,
                VehicleModelEngine.confidence != LOW,
            )
            .order_by(Engine.name, VehicleModelEngine.id)
        )
        return [(r[0], r[1], r[2]) for r in await self._session.execute(stmt)]

    async def engine_parts(self, engine_id: int) -> list[EnginePart]:
        stmt = (
            select(EnginePart)
            .where(EnginePart.engine_id == engine_id, EnginePart.confidence != LOW)
            .order_by(EnginePart.id)
        )
        return list((await self._session.execute(stmt)).scalars())

    async def cross_numbers(self, normalized: Collection[str]) -> list[PartCrossNumber]:
        stmt = (
            select(PartCrossNumber)
            .where(
                PartCrossNumber.part_normalized.in_(normalized), PartCrossNumber.confidence != LOW
            )
            .order_by(PartCrossNumber.oe_brand, PartCrossNumber.id)
        )
        return list((await self._session.execute(stmt)).scalars())

    async def products(self, normalized: Collection[str]) -> list[Injector]:
        stmt = (
            select(Injector)
            .where(Injector.oem_normalized.in_(normalized), Injector.is_active.is_(True))
            .order_by(Injector.id)
        )
        return list((await self._session.execute(stmt)).scalars().unique())

    async def find_number(self, normalized: str) -> list[tuple[EnginePart, str]]:
        """Детали с этим номером и названия их двигателей; номер автопроизводителя тоже подходит."""
        stmt = (
            select(EnginePart, Engine.name)
            .join(Engine, Engine.id == EnginePart.engine_id)
            .where(
                EnginePart.confidence != LOW,
                or_(
                    EnginePart.part_normalized == normalized,
                    EnginePart.part_normalized.in_(
                        select(PartCrossNumber.part_normalized).where(
                            PartCrossNumber.oe_normalized == normalized,
                            PartCrossNumber.confidence != LOW,
                        )
                    ),
                ),
            )
            .order_by(EnginePart.part_normalized, Engine.name)
        )
        return [(r[0], r[1]) for r in await self._session.execute(stmt)]
