from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import Cache
from app.core.deps import get_cache, get_session, get_storage
from app.core.ordering import MoveDirection
from app.core.storage import ImageStorage
from app.modules.catalog.admin_service import CatalogAdminService
from app.modules.catalog.dictionaries import SPECS, DictionaryAdminService, DictionarySpec
from app.modules.catalog.schemas import (
    AnalogLinkOut,
    DictionaryAdminOut,
    DictionaryIn,
    InjectorAdminCard,
    InjectorAdminPage,
    InjectorCreate,
    InjectorUpdate,
    VehicleCategoryAdminOut,
    VehicleCategoryIn,
)
from app.modules.catalog.service import DEFAULT_LIMIT, MAX_LIMIT
from app.modules.users.deps import require_admin

# Весь роутер закрыт ролью admin на уровне зависимости: забыть проверку в отдельном эндпоинте нельзя.
router = APIRouter(prefix="/admin/catalog", tags=["admin"], dependencies=[Depends(require_admin)])


def get_admin_service(
    session: AsyncSession = Depends(get_session),
    cache: Cache = Depends(get_cache),
    storage: ImageStorage = Depends(get_storage),
) -> CatalogAdminService:
    return CatalogAdminService(session, cache, storage)


@router.get("/injectors", response_model=InjectorAdminPage)
async def list_injectors(
    q: str | None = Query(None, min_length=3, max_length=64),
    cursor: str | None = None,
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    service: CatalogAdminService = Depends(get_admin_service),
) -> InjectorAdminPage:
    """Список вместе с товарами, снятыми с продажи; без кэша."""
    return await service.list_injectors(q, cursor, limit)


@router.get("/injectors/{injector_id}", response_model=InjectorAdminCard)
async def get_injector(
    injector_id: int, service: CatalogAdminService = Depends(get_admin_service)
) -> InjectorAdminCard:
    return await service.get(injector_id)


@router.post("/injectors", response_model=InjectorAdminCard, status_code=201)
async def create_injector(
    body: InjectorCreate, service: CatalogAdminService = Depends(get_admin_service)
) -> InjectorAdminCard:
    return await service.create(body)


@router.patch("/injectors/{injector_id}", response_model=InjectorAdminCard)
async def update_injector(
    injector_id: int,
    body: InjectorUpdate,
    service: CatalogAdminService = Depends(get_admin_service),
) -> InjectorAdminCard:
    return await service.update(injector_id, body)


# ----------------------------------------------------------------------------------- аналоги
@router.get("/injectors/{injector_id}/analogs", response_model=list[AnalogLinkOut])
async def list_analogs(
    injector_id: int, service: CatalogAdminService = Depends(get_admin_service)
) -> list[AnalogLinkOut]:
    """Товары, связанные с этим как аналоги (в обе стороны), в том числе скрытые."""
    return await service.list_analogs(injector_id)


@router.post("/injectors/{injector_id}/analogs/{other_id}", status_code=204)
async def add_analog(
    injector_id: int,
    other_id: int,
    service: CatalogAdminService = Depends(get_admin_service),
) -> Response:
    """Связывает товары как оригинал и аналог (симметрично, только в пределах класса)."""
    await service.add_analog(injector_id, other_id)
    return Response(status_code=204)


@router.delete("/injectors/{injector_id}/analogs/{other_id}", status_code=204)
async def remove_analog(
    injector_id: int,
    other_id: int,
    service: CatalogAdminService = Depends(get_admin_service),
) -> Response:
    await service.remove_analog(injector_id, other_id)
    return Response(status_code=204)


# ----------------------------------------------------------------------------------- типы техники
@router.get("/vehicle-categories", response_model=list[VehicleCategoryAdminOut])
async def list_vehicle_categories(
    service: CatalogAdminService = Depends(get_admin_service),
) -> list[VehicleCategoryAdminOut]:
    """Все типы техники с числом форсунок у каждого."""
    return await service.list_vehicle_categories()


@router.post("/vehicle-categories", response_model=VehicleCategoryAdminOut, status_code=201)
async def create_vehicle_category(
    body: VehicleCategoryIn, service: CatalogAdminService = Depends(get_admin_service)
) -> VehicleCategoryAdminOut:
    return await service.create_vehicle_category(body.name)


@router.patch("/vehicle-categories/{category_id}", status_code=204)
async def rename_vehicle_category(
    category_id: int,
    body: VehicleCategoryIn,
    service: CatalogAdminService = Depends(get_admin_service),
) -> Response:
    await service.rename_vehicle_category(category_id, body.name)
    return Response(status_code=204)


@router.delete("/vehicle-categories/{category_id}", status_code=204)
async def delete_vehicle_category(
    category_id: int, service: CatalogAdminService = Depends(get_admin_service)
) -> Response:
    await service.delete_vehicle_category(category_id)
    return Response(status_code=204)


@router.post("/vehicle-categories/{category_id}/move", status_code=204)
async def move_vehicle_category(
    category_id: int,
    direction: MoveDirection = Query(description="up или down"),
    service: CatalogAdminService = Depends(get_admin_service),
) -> Response:
    await service.move_vehicle_category(category_id, direction)
    return Response(status_code=204)


# ----------------------------------------------------------------------------------- справочники
def _register_dictionary(spec: DictionarySpec) -> None:
    """Четыре одинаковых действия для каждого справочника (производители, типы, приводы)."""

    def service(
        session: AsyncSession = Depends(get_session), cache: Cache = Depends(get_cache)
    ) -> DictionaryAdminService:
        return DictionaryAdminService(session, cache, spec)

    path = f"/{spec.key}"

    @router.get(path, response_model=list[DictionaryAdminOut], name=f"list_{spec.key}")
    async def list_items(
        class_id: int | None = Query(
            None, description="класс товаров: обязателен для типов и приводов"
        ),
        svc: DictionaryAdminService = Depends(service),
    ) -> list[DictionaryAdminOut]:
        return await svc.list(class_id)

    @router.post(
        path, response_model=DictionaryAdminOut, status_code=201, name=f"create_{spec.key}"
    )
    async def create_item(
        body: DictionaryIn, svc: DictionaryAdminService = Depends(service)
    ) -> DictionaryAdminOut:
        return await svc.create(body.name, body.class_id)

    @router.patch(path + "/{item_id}", status_code=204, name=f"rename_{spec.key}")
    async def rename_item(
        item_id: int, body: DictionaryIn, svc: DictionaryAdminService = Depends(service)
    ) -> Response:
        await svc.rename(item_id, body.name)
        return Response(status_code=204)

    @router.delete(path + "/{item_id}", status_code=204, name=f"delete_{spec.key}")
    async def delete_item(item_id: int, svc: DictionaryAdminService = Depends(service)) -> Response:
        await svc.delete(item_id)
        return Response(status_code=204)

    if spec.ordered:

        @router.post(path + "/{item_id}/move", status_code=204, name=f"move_{spec.key}")
        async def move_item(
            item_id: int,
            direction: MoveDirection = Query(description="up или down"),
            svc: DictionaryAdminService = Depends(service),
        ) -> Response:
            await svc.move(item_id, direction)
            return Response(status_code=204)


for _spec in SPECS.values():
    _register_dictionary(_spec)


# Привязка производителей к классам: один Bosch может быть и в форсунках, и в ТНВД.
def _manufacturer_service(
    session: AsyncSession = Depends(get_session), cache: Cache = Depends(get_cache)
) -> DictionaryAdminService:
    return DictionaryAdminService(session, cache, SPECS["manufacturers"])


@router.post("/classes/{class_id}/manufacturers/{manufacturer_id}", status_code=204)
async def link_manufacturer(
    class_id: int,
    manufacturer_id: int,
    svc: DictionaryAdminService = Depends(_manufacturer_service),
) -> Response:
    """Относит существующего производителя к классу товаров (повтор безопасен)."""
    await svc.link_manufacturer(class_id, manufacturer_id)
    return Response(status_code=204)


@router.delete("/classes/{class_id}/manufacturers/{manufacturer_id}", status_code=204)
async def unlink_manufacturer(
    class_id: int,
    manufacturer_id: int,
    svc: DictionaryAdminService = Depends(_manufacturer_service),
) -> Response:
    """Убирает производителя из класса; нельзя, пока в классе есть его товары (409)."""
    await svc.unlink_manufacturer(class_id, manufacturer_id)
    return Response(status_code=204)
