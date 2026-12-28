from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_session
from app.modules.users.deps import get_current_user
from app.modules.vehicles.schemas import KnownNumberOut, MakeOut, ModelEngineOut, VehicleModelOut
from app.modules.vehicles.service import VehicleService

# Списки справочника только для вошедших, а детали двигателя только для своих автомобилей (garage/router.py):
# данные собраны для магазина, и выкачать их целиком без аккаунта не должно быть просто.
router = APIRouter(prefix="/vehicles", tags=["vehicles"])
_signed_in = [Depends(get_current_user)]


def get_vehicle_service(session: AsyncSession = Depends(get_session)) -> VehicleService:
    return VehicleService(session)


@router.get("/makes", response_model=list[MakeOut], dependencies=_signed_in)
async def makes(service: VehicleService = Depends(get_vehicle_service)) -> list[MakeOut]:
    return await service.makes()


@router.get("/models", response_model=list[VehicleModelOut], dependencies=_signed_in)
async def models(
    make: str = Query(max_length=60), service: VehicleService = Depends(get_vehicle_service)
) -> list[VehicleModelOut]:
    """Модели марки (у автомобилей по поколениям). Неизвестная марка: пустой список."""
    return await service.models(make)


@router.get(
    "/models/{model_id}/engines", response_model=list[ModelEngineOut], dependencies=_signed_in
)
async def model_engines(
    model_id: int, service: VehicleService = Depends(get_vehicle_service)
) -> list[ModelEngineOut]:
    return await service.model_engines(model_id)


@router.get("/numbers", response_model=list[KnownNumberOut])
async def find_number(
    q: str = Query(max_length=64), service: VehicleService = Depends(get_vehicle_service)
) -> list[KnownNumberOut]:
    """Точный поиск номера детали или номера автопроизводителя (для пустого результата в магазине)."""
    return await service.find_number(q)
