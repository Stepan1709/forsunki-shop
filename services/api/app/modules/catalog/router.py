from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import Cache
from app.core.config import Settings
from app.core.deps import get_cache, get_session, get_settings, get_storage
from app.core.storage import ImageStorage
from app.modules.catalog.admin_router import get_admin_service
from app.modules.catalog.admin_service import CatalogAdminService
from app.modules.catalog.models import InjectorCondition
from app.modules.catalog.repository import MIN_SEARCH_LENGTH, InjectorFilter
from app.modules.catalog.schemas import (
    DictionaryItemOut,
    EngineOut,
    ImageOrderIn,
    InjectorAdminCard,
    InjectorCard,
    InjectorListItem,
    InjectorPage,
    ManufacturerOut,
    SitemapItem,
    VehicleCategoryOut,
)
from app.modules.catalog.service import DEFAULT_LIMIT, MAX_LIMIT, CatalogService
from app.modules.users.deps import require_admin
from app.modules.users.models import User

router = APIRouter(prefix="/catalog", tags=["catalog"])


def get_catalog_service(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    cache: Cache = Depends(get_cache),
    storage: ImageStorage = Depends(get_storage),
) -> CatalogService:
    return CatalogService(session, settings, cache, storage)


def _cache_header(response: Response, hit: bool) -> None:
    # По заголовку видно, откуда пришёл ответ: удобно для проверки кэша и замеров.
    response.headers["X-Cache"] = "HIT" if hit else "MISS"


@router.get("/engines", response_model=list[EngineOut])
async def search_engines(
    q: str = Query(min_length=2, max_length=64, description="часть названия двигателя"),
    service: CatalogService = Depends(get_catalog_service),
) -> list[EngineOut]:
    """Поиск двигателей справочника (до 10) для автодополнения в форме «Мой автомобиль»."""
    return await service.search_engines(q)


@router.get("/classes", response_model=list[DictionaryItemOut])
async def product_classes(
    service: CatalogService = Depends(get_catalog_service),
) -> list[DictionaryItemOut]:
    """Классы товаров (форсунки, ТНВД...) по порядку списка."""
    return await service.list_classes()


@router.get("/manufacturers", response_model=list[ManufacturerOut])
async def manufacturers(
    class_: str | None = Query(None, alias="class", max_length=100, description="slug класса"),
    service: CatalogService = Depends(get_catalog_service),
) -> list[ManufacturerOut]:
    """Производители; с `class` только те, что относятся к классу."""
    return await service.list_manufacturers(class_)


@router.get("/types", response_model=list[DictionaryItemOut])
async def injector_types(
    class_: str | None = Query(None, alias="class", max_length=100, description="slug класса"),
    service: CatalogService = Depends(get_catalog_service),
) -> list[DictionaryItemOut]:
    """Типы для фильтра и формы (по порядку списка); с `class` только типы этого класса."""
    return await service.list_types(class_)


@router.get("/actuators", response_model=list[DictionaryItemOut])
async def injector_actuators(
    class_: str | None = Query(None, alias="class", max_length=100, description="slug класса"),
    service: CatalogService = Depends(get_catalog_service),
) -> list[DictionaryItemOut]:
    """Приводы клапана для фильтра и формы (по порядку списка); с `class` только этого класса."""
    return await service.list_actuators(class_)


@router.get("/vehicle-categories", response_model=list[VehicleCategoryOut])
async def vehicle_categories(
    service: CatalogService = Depends(get_catalog_service),
) -> list[VehicleCategoryOut]:
    """Типы техники для фильтра магазина (по порядку списка)."""
    return await service.list_vehicle_categories()


@router.get("/injectors", response_model=InjectorPage)
async def list_injectors(
    response: Response,
    class_: str | None = Query(
        None, alias="class", max_length=100, description="slug класса товаров"
    ),
    manufacturer: str | None = Query(None, description="slug производителя, например bosch"),
    type_: str | None = Query(
        None, alias="type", max_length=100, description="slug типа, например common_rail"
    ),
    condition: InjectorCondition | None = None,
    actuator: str | None = Query(None, max_length=100, description="slug привода, например piezo"),
    engine_id: int | None = Query(
        None, description="подходит к двигателю (id из /catalog/engines)"
    ),
    vehicle: list[int] = Query(
        default_factory=list,
        description="id типов техники (можно несколько: подходит любой из них)",
    ),
    q: str | None = Query(
        None, min_length=MIN_SEARCH_LENGTH, max_length=64, description="артикул или двигатель"
    ),
    cursor: str | None = None,
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    service: CatalogService = Depends(get_catalog_service),
) -> InjectorPage:
    flt = InjectorFilter(
        product_class=class_,
        manufacturer=manufacturer,
        type=type_,
        condition=condition,
        actuator=actuator,
        vehicle_categories=tuple(vehicle),
        engine_id=engine_id,
        q=q,
    )
    page, hit = await service.list_injectors(flt, cursor, limit)
    _cache_header(response, hit)
    return page


@router.get("/new", response_model=list[InjectorListItem])
async def new_injectors(
    response: Response,
    class_: str | None = Query(None, alias="class", max_length=100, description="slug класса"),
    service: CatalogService = Depends(get_catalog_service),
) -> list[InjectorListItem]:
    """Новинки (до 8), недавно отмеченные первыми; только активные товары (с `class` одного класса)."""
    items, hit = await service.list_new(class_)
    _cache_header(response, hit)
    return items


@router.get("/sitemap", response_model=list[SitemapItem])
async def sitemap(service: CatalogService = Depends(get_catalog_service)) -> list[SitemapItem]:
    """Все товары, видимые покупателю, с датой изменения: для карты сайта."""
    return await service.sitemap()


@router.get("/injectors/{injector_id}", response_model=InjectorCard)
async def get_injector(
    injector_id: Annotated[int, Path(ge=1, le=2**31 - 1)],
    response: Response,
    service: CatalogService = Depends(get_catalog_service),
) -> InjectorCard:
    card, hit = await service.get_card(injector_id)
    _cache_header(response, hit)
    return card


@router.post("/injectors/{injector_id}/images", response_model=InjectorAdminCard, status_code=201)
async def add_injector_image(
    injector_id: int,
    file: UploadFile,
    _admin: User = Depends(require_admin),
    settings: Settings = Depends(get_settings),
    service: CatalogService = Depends(get_catalog_service),
    admin_service: CatalogAdminService = Depends(get_admin_service),
) -> InjectorAdminCard:
    """Добавляет изображение в конец списка (не больше `image_max_per_injector`)."""
    # Читаем на 1 байт больше лимита: так отличаем «ровно в пределах» от «слишком большой», не загружая
    # в память файл неограниченного размера.
    data = await file.read(settings.image_max_bytes + 1)
    await service.add_image(injector_id, data, file.content_type or "")
    # Ответ строится по админской карточке: она доступна и для скрытого товара (публичная показывает только активные).
    return await admin_service.get(injector_id)


@router.put("/injectors/{injector_id}/images/order", response_model=InjectorAdminCard)
async def reorder_injector_images(
    injector_id: int,
    body: ImageOrderIn,
    _admin: User = Depends(require_admin),
    service: CatalogService = Depends(get_catalog_service),
    admin_service: CatalogAdminService = Depends(get_admin_service),
) -> InjectorAdminCard:
    await service.reorder_images(injector_id, body.image_ids)
    return await admin_service.get(injector_id)


@router.delete("/injectors/{injector_id}/images/{image_id}", status_code=204)
async def delete_injector_image(
    injector_id: int,
    image_id: int,
    _admin: User = Depends(require_admin),
    service: CatalogService = Depends(get_catalog_service),
) -> Response:
    await service.delete_image(injector_id, image_id)
    return Response(status_code=204)
