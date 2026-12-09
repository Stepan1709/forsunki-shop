from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_session
from app.modules.site_settings.schemas import PublicSettings, SettingOut, SettingUpdate
from app.modules.site_settings.service import SiteSettingsService
from app.modules.users.deps import require_admin
from app.modules.users.models import User

# Публичная часть: покупателю нужно знать, какие способы оплаты доступны (корзина, оформление).
router = APIRouter(prefix="/settings", tags=["settings"])

# Админская часть закрыта ролью admin на уровне роутера: забыть проверку в отдельном эндпоинте нельзя.
admin_router = APIRouter(
    prefix="/admin/settings", tags=["admin"], dependencies=[Depends(require_admin)]
)


def get_service(session: AsyncSession = Depends(get_session)) -> SiteSettingsService:
    return SiteSettingsService(session)


@router.get("/public", response_model=PublicSettings)
async def public_settings(service: SiteSettingsService = Depends(get_service)) -> PublicSettings:
    return await service.public()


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
