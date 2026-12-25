from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.deps import get_session, get_settings
from app.modules.garage.schemas import VehicleIn, VehicleOut
from app.modules.garage.service import GarageService
from app.modules.users.deps import get_current_user
from app.modules.users.models import User
from app.modules.vehicles.schemas import EnginePartsOut

router = APIRouter(prefix="/garage", tags=["garage"])


def get_garage_service(
    session: AsyncSession = Depends(get_session), settings: Settings = Depends(get_settings)
) -> GarageService:
    return GarageService(session, settings)


@router.get("", response_model=list[VehicleOut])
async def list_vehicles(
    user: User = Depends(get_current_user), service: GarageService = Depends(get_garage_service)
) -> list[VehicleOut]:
    """Автомобили текущего пользователя."""
    return [VehicleOut.model_validate(v) for v in await service.list(user.id)]


@router.post("", response_model=VehicleOut, status_code=201)
async def add_vehicle(
    body: VehicleIn,
    user: User = Depends(get_current_user),
    service: GarageService = Depends(get_garage_service),
) -> VehicleOut:
    """Добавляет автомобиль. Двигатель необязателен: из справочника (`engine_id`) или текстом (`engine_text`)."""
    return VehicleOut.model_validate(await service.add(user.id, body))


@router.put("/{vehicle_id}", response_model=VehicleOut)
async def update_vehicle(
    vehicle_id: int,
    body: VehicleIn,
    user: User = Depends(get_current_user),
    service: GarageService = Depends(get_garage_service),
) -> VehicleOut:
    return VehicleOut.model_validate(await service.update(user.id, vehicle_id, body))


@router.delete("/{vehicle_id}", status_code=204)
async def delete_vehicle(
    vehicle_id: int,
    user: User = Depends(get_current_user),
    service: GarageService = Depends(get_garage_service),
) -> Response:
    await service.delete(user.id, vehicle_id)
    return Response(status_code=204)


@router.get("/{vehicle_id}/parts", response_model=EnginePartsOut)
async def vehicle_parts(
    vehicle_id: int,
    user: User = Depends(get_current_user),
    service: GarageService = Depends(get_garage_service),
) -> EnginePartsOut:
    """Форсунки, ТНВД и другие детали для двигателя автомобиля и товары магазина с этими номерами."""
    return await service.parts(user.id, vehicle_id)
