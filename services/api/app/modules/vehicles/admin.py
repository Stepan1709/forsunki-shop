"""База знаний по технике для администратора: спорные строки, двигатели с деталями, чего не хватает покупателям."""

from datetime import UTC, datetime
from typing import Any, Literal

import structlog
from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import Cache
from app.core.deps import get_cache, get_session
from app.core.errors import NotFoundError
from app.modules.catalog.models import Engine
from app.modules.garage.models import UserVehicle
from app.modules.users.deps import require_admin
from app.modules.users.models import User
from app.modules.vehicles.models import (
    Confidence,
    EnginePart,
    Review,
    VehicleModel,
    VehicleModelEngine,
)
from app.modules.vehicles.service import model_title

log = structlog.get_logger("vehicles")

_ENGINES_LIMIT = 50
_MISSING_LIMIT = 100


class _Reviewed(BaseModel):
    id: int
    confidence: str
    review: str | None
    note: str | None
    source_url: str


class PartAdminOut(_Reviewed):
    engine_id: int
    engine_name: str
    kind: str
    manufacturer: str
    part_number: str
    fits_note: str | None
    source_url_2: str | None


class LinkAdminOut(_Reviewed):
    engine_id: int
    engine_name: str
    vehicle: str
    trade_name: str


class DisputedOut(BaseModel):
    """Строки, где нужно решение: низкая уверенность. Уже решённые идут следом, чтобы решение можно было отменить."""

    parts: list[PartAdminOut]
    links: list[LinkAdminOut]


class EngineRowOut(BaseModel):
    id: int
    name: str
    parts_count: int
    models_count: int


class EngineAdminOut(BaseModel):
    id: int
    name: str
    aliases: str | None
    source_url: str | None
    parts: list[PartAdminOut]
    links: list[LinkAdminOut]


class MissingOut(BaseModel):
    """Машина, которую покупатели вписали сами. Без данных о покупателях: только сколько раз."""

    make: str
    model: str
    engine: str | None
    count: int


class ReviewIn(BaseModel):
    review: Literal["confirmed", "hidden"] | None  # null возвращает решение по умолчанию


def _part_out(part: EnginePart, engine_name: str) -> PartAdminOut:
    return PartAdminOut(
        id=part.id,
        confidence=part.confidence,
        review=part.review,
        note=part.note,
        source_url=part.source_url,
        source_url_2=part.source_url_2,
        engine_id=part.engine_id,
        engine_name=engine_name,
        kind=part.kind,
        manufacturer=part.manufacturer,
        part_number=part.part_number,
        fits_note=part.fits_note,
    )


def _link_out(link: VehicleModelEngine, model: VehicleModel, engine_name: str) -> LinkAdminOut:
    return LinkAdminOut(
        id=link.id,
        confidence=link.confidence,
        review=link.review,
        note=link.note,
        source_url=link.source_url,
        engine_id=link.engine_id,
        engine_name=engine_name,
        vehicle=f"{model.make} {model_title(model)}",
        trade_name=link.trade_name,
    )


class VehicleAdminService:
    def __init__(self, session: AsyncSession, cache: Cache) -> None:
        self._session = session
        self._cache = cache

    async def _parts(self, *where: Any) -> list[PartAdminOut]:
        stmt = (
            select(EnginePart, Engine.name)
            .join(Engine, Engine.id == EnginePart.engine_id)
            .where(*where)
            # Без решения первыми, дальше по двигателям.
            .order_by(EnginePart.review.is_not(None), Engine.name, EnginePart.kind, EnginePart.id)
        )
        return [_part_out(r[0], r[1]) for r in await self._session.execute(stmt)]

    async def _links(self, *where: Any) -> list[LinkAdminOut]:
        stmt = (
            select(VehicleModelEngine, VehicleModel, Engine.name)
            .join(VehicleModel, VehicleModel.id == VehicleModelEngine.vehicle_model_id)
            .join(Engine, Engine.id == VehicleModelEngine.engine_id)
            .where(*where)
            .order_by(
                VehicleModelEngine.review.is_not(None),
                VehicleModel.make,
                VehicleModel.model,
                VehicleModelEngine.id,
            )
        )
        return [_link_out(r[0], r[1], r[2]) for r in await self._session.execute(stmt)]

    async def disputed(self) -> DisputedOut:
        low = Confidence.LOW
        return DisputedOut(
            parts=await self._parts(
                or_(EnginePart.confidence == low, EnginePart.review.is_not(None))
            ),
            links=await self._links(
                or_(VehicleModelEngine.confidence == low, VehicleModelEngine.review.is_not(None))
            ),
        )

    async def engines(self, q: str) -> list[EngineRowOut]:
        parts = (
            select(func.count(EnginePart.id))
            .where(EnginePart.engine_id == Engine.id)
            .scalar_subquery()
        )
        models = (
            select(func.count(VehicleModelEngine.vehicle_model_id.distinct()))
            .where(VehicleModelEngine.engine_id == Engine.id)
            .scalar_subquery()
        )
        stmt = select(Engine.id, Engine.name, parts, models).where(Engine.key.is_not(None))
        if q := q.strip():
            stmt = stmt.where(
                or_(
                    Engine.name.icontains(q, autoescape=True),
                    Engine.aliases.icontains(q, autoescape=True),
                )
            )
        stmt = stmt.order_by(Engine.name).limit(_ENGINES_LIMIT)
        return [
            EngineRowOut(id=r[0], name=r[1], parts_count=r[2], models_count=r[3])
            for r in await self._session.execute(stmt)
        ]

    async def engine(self, engine_id: int) -> EngineAdminOut:
        engine = await self._session.get(Engine, engine_id)
        if engine is None or engine.key is None:
            raise NotFoundError("Двигатель не найден")
        return EngineAdminOut(
            id=engine.id,
            name=engine.name,
            aliases=engine.aliases,
            source_url=engine.source_url,
            parts=await self._parts(EnginePart.engine_id == engine_id),
            links=await self._links(VehicleModelEngine.engine_id == engine_id),
        )

    async def review(
        self,
        table: type[EnginePart] | type[VehicleModelEngine],
        row_id: int,
        review: str | None,
        admin: User,
    ) -> None:
        row: EnginePart | VehicleModelEngine | None = await self._session.get(table, row_id)
        if row is None:
            raise NotFoundError("Запись не найдена")
        row.review = Review(review) if review else None
        row.reviewed_at = datetime.now(UTC) if review else None
        row.reviewed_by = admin.id if review else None
        await self._session.commit()
        # От базы знаний зависят применимость и поиск в каталоге, а они кэшируются.
        await self._cache.bump_version()
        log.info("knowledge_reviewed", table=table.__tablename__, row_id=row_id, review=review)

    async def missing(self) -> list[MissingOut]:
        """Машины покупателей, которых нет в базе: модель вписана вручную или двигатель указан текстом."""
        engine_name = func.coalesce(UserVehicle.engine_text, Engine.name)
        count = func.count(UserVehicle.id)
        stmt = (
            select(
                func.min(UserVehicle.make),
                func.min(UserVehicle.model),
                func.min(engine_name),
                count,
            )
            .outerjoin(Engine, Engine.id == UserVehicle.engine_id)
            .where(
                or_(UserVehicle.vehicle_model_id.is_(None), UserVehicle.engine_text.is_not(None))
            )
            # «bmw x5» и «BMW X5» это одна строка.
            .group_by(
                func.lower(UserVehicle.make), func.lower(UserVehicle.model), func.lower(engine_name)
            )
            .order_by(count.desc(), func.min(UserVehicle.make), func.min(UserVehicle.model))
            .limit(_MISSING_LIMIT)
        )
        return [
            MissingOut(make=r[0], model=r[1], engine=r[2], count=r[3])
            for r in await self._session.execute(stmt)
        ]


# Роль проверяется на уровне роутера: забыть проверку в отдельном эндпоинте нельзя.
router = APIRouter(prefix="/admin/vehicles", tags=["admin"], dependencies=[Depends(require_admin)])


def get_admin_service(
    session: AsyncSession = Depends(get_session), cache: Cache = Depends(get_cache)
) -> VehicleAdminService:
    return VehicleAdminService(session, cache)


@router.get("/disputed", response_model=DisputedOut)
async def disputed(service: VehicleAdminService = Depends(get_admin_service)) -> DisputedOut:
    return await service.disputed()


@router.get("/engines", response_model=list[EngineRowOut])
async def engines(
    q: str = Query(default="", max_length=100),
    service: VehicleAdminService = Depends(get_admin_service),
) -> list[EngineRowOut]:
    """Двигатели базы знаний (до 50) по части названия или другого обозначения."""
    return await service.engines(q)


@router.get("/engines/{engine_id}", response_model=EngineAdminOut)
async def engine(
    engine_id: int, service: VehicleAdminService = Depends(get_admin_service)
) -> EngineAdminOut:
    """Двигатель со всеми деталями и машинами, в том числе скрытыми от покупателя, и с источниками."""
    return await service.engine(engine_id)


@router.get("/missing", response_model=list[MissingOut])
async def missing(service: VehicleAdminService = Depends(get_admin_service)) -> list[MissingOut]:
    return await service.missing()


@router.put("/parts/{row_id}/review", status_code=204)
async def review_part(
    row_id: int,
    body: ReviewIn,
    admin: User = Depends(require_admin),
    service: VehicleAdminService = Depends(get_admin_service),
) -> Response:
    await service.review(EnginePart, row_id, body.review, admin)
    return Response(status_code=204)


@router.put("/links/{row_id}/review", status_code=204)
async def review_link(
    row_id: int,
    body: ReviewIn,
    admin: User = Depends(require_admin),
    service: VehicleAdminService = Depends(get_admin_service),
) -> Response:
    await service.review(VehicleModelEngine, row_id, body.review, admin)
    return Response(status_code=204)
