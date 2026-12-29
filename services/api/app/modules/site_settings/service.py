"""Чтение и изменение настроек сайта."""

import structlog
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import Cache
from app.core.errors import NotFoundError
from app.modules.site_settings.models import SiteSetting, SiteText
from app.modules.site_settings.registry import (
    CASH_PAYMENT,
    HOME_FIELDS,
    ONLINE_PAYMENT,
    SETTINGS,
    SHOP_FIELDS,
)
from app.modules.site_settings.schemas import (
    HomeTextsIn,
    PublicSettings,
    SettingOut,
    ShopProfile,
    ShopProfileAdminOut,
    ShopProfileIn,
)
from app.modules.users.models import User

log = structlog.get_logger("site_settings")


SHOP_CACHE_KEY = "site:shop_profile"
SHOP_CACHE_TTL = 300


class SiteSettingsService:
    def __init__(self, session: AsyncSession, cache: Cache | None = None) -> None:
        self._session = session
        self._cache = cache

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
                index_elements=["key"],
                # updated_at явно: onupdate модели при ON CONFLICT не действует.
                set_={"value": value, "updated_by": admin.id, "updated_at": func.now()},
            )
        )
        await self._session.commit()
        log.info("site_setting_changed", key=key, value=value, admin_id=str(admin.id))
        return next(item for item in await self.list_all() if item.key == key)

    # --------------------------------------------------------------------------------------- данные сайта
    async def _shop_values(self) -> dict[str, str]:
        rows = (await self._session.execute(select(SiteText.key, SiteText.value))).all()
        stored = {key: value for key, value in rows}  # noqa: C416
        values = {key: stored.get(key, default) for key, (_, default, _) in SHOP_FIELDS.items()}
        # У текстов главной пустое значение значит «по умолчанию» (страница не остаётся без заголовка).
        values.update(
            {key: stored.get(key) or default for key, (_, default, _) in HOME_FIELDS.items()}
        )
        return values

    async def shop_profile(self) -> ShopProfile:
        if self._cache is None:
            return ShopProfile(**await self._shop_values())
        data, _ = await self._cache.get_or_load(SHOP_CACHE_KEY, SHOP_CACHE_TTL, self._shop_values)
        return ShopProfile(**data)

    async def shop_profile_admin(self) -> ShopProfileAdminOut:
        """Данные сайта и кто и когда менял их в последний раз (без кеша: страница настроек всегда свежая)."""
        values = await self._shop_values()
        last = (
            await self._session.execute(
                select(SiteText.updated_at, User.email)
                .outerjoin(User, User.id == SiteText.updated_by)
                .order_by(SiteText.updated_at.desc())
                .limit(1)
            )
        ).first()
        return ShopProfileAdminOut(
            **values,
            updated_at=last.updated_at if last else None,
            updated_by_email=last.email if last else None,
        )

    async def update_shop_profile(self, data: ShopProfileIn, admin: User) -> ShopProfileAdminOut:
        return await self._save_texts(data.model_dump(), admin, "shop_profile_changed")

    async def update_home_texts(self, data: HomeTextsIn, admin: User) -> ShopProfileAdminOut:
        return await self._save_texts(data.model_dump(), admin, "home_texts_changed")

    async def _save_texts(
        self, values: dict[str, str], admin: User, event: str
    ) -> ShopProfileAdminOut:
        # Одним оператором: одновременная правка двумя администраторами не даёт ошибки уникальности.
        stmt = insert(SiteText).values(
            [{"key": key, "value": value, "updated_by": admin.id} for key, value in values.items()]
        )
        await self._session.execute(
            stmt.on_conflict_do_update(
                index_elements=["key"],
                set_={
                    "value": stmt.excluded.value,
                    "updated_by": admin.id,
                    "updated_at": func.now(),
                },
            )
        )
        await self._session.commit()
        if self._cache is not None:
            # Сброс после commit: иначе параллельный запрос мог бы снова положить в кеш старое.
            await self._cache.delete(SHOP_CACHE_KEY)
        log.info(event, fields=sorted(values), admin_id=str(admin.id))
        return await self.shop_profile_admin()
