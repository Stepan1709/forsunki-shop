from fastapi import APIRouter, Depends, Query, Response, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import Cache
from app.core.config import Settings
from app.core.deps import get_cache, get_session, get_settings, get_storage
from app.core.ordering import MoveDirection
from app.core.storage import ImageStorage
from app.modules.content.schemas import (
    AboutAdminOut,
    AboutOut,
    FaqAdminOut,
    FaqCreate,
    FaqUpdate,
    PageOut,
    PageUpdate,
    PhotoOut,
    PhotoUpdate,
)
from app.modules.content.service import ContentService
from app.modules.users.deps import require_admin

# Публичная часть: страница «О нас» открыта всем, как и каталог.
router = APIRouter(prefix="/content", tags=["content"])

# Админская часть закрыта ролью admin на уровне всего роутера: забыть проверку в отдельном эндпоинте нельзя.
admin_router = APIRouter(
    prefix="/admin/content", tags=["admin"], dependencies=[Depends(require_admin)]
)


def get_content_service(
    session: AsyncSession = Depends(get_session),
    cache: Cache = Depends(get_cache),
    storage: ImageStorage = Depends(get_storage),
    settings: Settings = Depends(get_settings),
) -> ContentService:
    return ContentService(session, cache, storage, settings)


@router.get("/about", response_model=AboutOut)
async def about(service: ContentService = Depends(get_content_service)) -> AboutOut:
    return await service.about()


@admin_router.get("", response_model=AboutAdminOut)
async def overview(service: ContentService = Depends(get_content_service)) -> AboutAdminOut:
    """Тексты блоков и все вопросы, в том числе скрытые."""
    return await service.overview()


@admin_router.put("/pages/{slug}", response_model=PageOut)
async def update_page(
    slug: str, body: PageUpdate, service: ContentService = Depends(get_content_service)
) -> PageOut:
    return await service.update_page(slug, body)


@admin_router.post("/faq", response_model=FaqAdminOut, status_code=201)
async def create_faq(
    body: FaqCreate, service: ContentService = Depends(get_content_service)
) -> FaqAdminOut:
    return await service.create_faq(body)


@admin_router.patch("/faq/{faq_id}", response_model=FaqAdminOut)
async def update_faq(
    faq_id: int, body: FaqUpdate, service: ContentService = Depends(get_content_service)
) -> FaqAdminOut:
    return await service.update_faq(faq_id, body)


@admin_router.delete("/faq/{faq_id}", status_code=204)
async def delete_faq(
    faq_id: int, service: ContentService = Depends(get_content_service)
) -> Response:
    await service.delete_faq(faq_id)
    return Response(status_code=204)


@admin_router.post("/faq/{faq_id}/move", status_code=204)
async def move_faq(
    faq_id: int,
    direction: MoveDirection = Query(description="up или down"),
    service: ContentService = Depends(get_content_service),
) -> Response:
    await service.move_faq(faq_id, direction)
    return Response(status_code=204)


@admin_router.post("/photos", response_model=PhotoOut, status_code=201)
async def add_photo(
    file: UploadFile,
    settings: Settings = Depends(get_settings),
    service: ContentService = Depends(get_content_service),
) -> PhotoOut:
    """Добавляет фото мастерской в конец списка (не больше `about_photos_max`)."""
    # На 1 байт больше лимита: превышение видно, а файл любого размера в память не читается.
    data = await file.read(settings.image_max_bytes + 1)
    return await service.add_photo(data, file.content_type or "")


@admin_router.patch("/photos/{photo_id}", response_model=PhotoOut)
async def update_photo(
    photo_id: int, body: PhotoUpdate, service: ContentService = Depends(get_content_service)
) -> PhotoOut:
    return await service.update_photo(photo_id, body)


@admin_router.delete("/photos/{photo_id}", status_code=204)
async def delete_photo(
    photo_id: int, service: ContentService = Depends(get_content_service)
) -> Response:
    await service.delete_photo(photo_id)
    return Response(status_code=204)


@admin_router.post("/photos/{photo_id}/move", status_code=204)
async def move_photo(
    photo_id: int,
    direction: MoveDirection = Query(description="up или down"),
    service: ContentService = Depends(get_content_service),
) -> Response:
    await service.move_photo(photo_id, direction)
    return Response(status_code=204)
