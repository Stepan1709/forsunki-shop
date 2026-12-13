from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import Cache
from app.core.deps import get_cache, get_session
from app.modules.site_settings.schemas import (
    HomeTextsIn,
    PublicSettings,
    SettingOut,
    SettingUpdate,
    ShopProfile,
    ShopProfileAdminOut,
    ShopProfileIn,
)
from app.modules.site_settings.service import SiteSettingsService
from app.modules.users.deps import require_admin
from app.modules.users.models import User

# Публичная часть: покупателю нужно знать, какие способы оплаты доступны (корзина, оформление).
router = APIRouter(prefix="/settings", tags=["settings"])

# Админская часть закрыта ролью admin на уровне роутера: забыть проверку в отдельном эндпоинте нельзя.
admin_router = APIRouter(
    prefix="/admin/settings", tags=["admin"], dependencies=[Depends(require_admin)]
)


def get_service(
    session: AsyncSession = Depends(get_session), cache: Cache = Depends(get_cache)
) -> SiteSettingsService:
    return SiteSettingsService(session, cache)


@router.get("/public", response_model=PublicSettings)
async def public_settings(service: SiteSettingsService = Depends(get_service)) -> PublicSettings:
    return await service.public()


@router.get("/shop", response_model=ShopProfile)
async def shop_profile(service: SiteSettingsService = Depends(get_service)) -> ShopProfile:
    """Название, контакты и реквизиты сайта: шапка, подвал, страницы, письма."""
    return await service.shop_profile()


# Маршруты /shop и /home стоят выше `/{key}`: иначе «shop» приняли бы за ключ переключателя.
@admin_router.get("/shop", response_model=ShopProfileAdminOut)
async def shop_profile_admin(
    service: SiteSettingsService = Depends(get_service),
) -> ShopProfileAdminOut:
    return await service.shop_profile_admin()


@admin_router.put("/shop", response_model=ShopProfileAdminOut)
async def update_shop_profile(
    body: ShopProfileIn,
    admin: User = Depends(require_admin),
    service: SiteSettingsService = Depends(get_service),
) -> ShopProfileAdminOut:
    return await service.update_shop_profile(body, admin)


@admin_router.put("/home", response_model=ShopProfileAdminOut)
async def update_home_texts(
    body: HomeTextsIn,
    admin: User = Depends(require_admin),
    service: SiteSettingsService = Depends(get_service),
) -> ShopProfileAdminOut:
    """Тексты главной страницы, подвала и описания; пустое поле возвращает текст по умолчанию."""
    return await service.update_home_texts(body, admin)


@admin_router.get("", response_model=list[SettingOut])
async def list_settings(service: SiteSettingsService = Depends(get_service)) -> list[SettingOut]:
    return await service.list_all()


@admin_router.put("/{key}", response_model=SettingOut)
async def update_setting(
    key: str,
    body: SettingUpdate,
    admin: User = Depends(require_admin),
    service: SiteSettingsService = Depends(get_service),
) -> SettingOut:
    """Включает или выключает настройку. Неизвестный ключ: 404."""
    return await service.set(key, body.value, admin)
