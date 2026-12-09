"""Чтение и изменение настроек сайта."""

import structlog
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.modules.site_settings.models import SiteSetting
from app.modules.site_settings.registry import CASH_PAYMENT, ONLINE_PAYMENT, SETTINGS
from app.modules.site_settings.schemas import PublicSettings, SettingOut
from app.modules.users.models import User

log = structlog.get_logger("site_settings")


class SiteSettingsService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def values(self) -> dict[str, bool]:
        """Значения всех известных настроек: сохранённые, а для остальных значение по умолчанию из кода."""
        rows = await self._session.execute(select(SiteSetting.key, SiteSetting.value))
        stored = dict(rows.all())
        return {key: stored.get(key, definition.default) for key, definition in SETTINGS.items()}

    async def public(self) -> PublicSettings:
        values = await self.values()
        return PublicSettings(
            online_payment_enabled=values[ONLINE_PAYMENT],
            cash_payment_enabled=values[CASH_PAYMENT],
        )

    async def list_all(self) -> list[SettingOut]:
        rows = {
            row.SiteSetting.key: (row.SiteSetting, row.email)
            for row in (
                await self._session.execute(
                    select(SiteSetting, User.email).outerjoin(
                        User, User.id == SiteSetting.updated_by
                    )
                )
            ).all()
        }
        items: list[SettingOut] = []
        for key, definition in SETTINGS.items():
            stored, email = rows.get(key, (None, None))
            items.append(
                SettingOut(
                    key=key,
                    title=definition.title,
                    description=definition.description,
                    value=stored.value if stored else definition.default,
                    updated_at=stored.updated_at if stored else None,
                    updated_by_email=email,
                )
            )
        return items

    async def set(self, key: str, value: bool, admin: User) -> SettingOut:
        if key not in SETTINGS:
            raise NotFoundError("Такой настройки нет")
        # Одним оператором: два администратора, меняющие одну настройку одновременно, не получат ошибку уникальности.
        await self._session.execute(
            insert(SiteSetting)
            .values(key=key, value=value, updated_by=admin.id)
            .on_conflict_do_update(
                index_elements=["key"], set_={"value": value, "updated_by": admin.id}
            )
        )
        await self._session.commit()
        log.info("site_setting_changed", key=key, value=value, admin_id=str(admin.id))
        return next(item for item in await self.list_all() if item.key == key)
