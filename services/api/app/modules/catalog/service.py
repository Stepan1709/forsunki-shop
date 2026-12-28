"""Бизнес-логика каталога: чтение через кэш и управление изображениями товаров."""

import base64
import binascii
import hashlib
import json
import uuid
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import Cache
from app.core.config import Settings
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.images import image_extension
from app.core.storage import ImageStorage
from app.modules.catalog.models import Injector, InjectorImage
from app.modules.catalog.repository import CatalogRepository, InjectorFilter
from app.modules.catalog.schemas import (
    DictionaryItemOut,
    EngineOut,
    InjectorCard,
    InjectorListItem,
    InjectorPage,
    ManufacturerOut,
    SitemapItem,
    VehicleCategoryOut,
)

log = structlog.get_logger("catalog")

DEFAULT_LIMIT = 20
MAX_LIMIT = 100
SITEMAP_LIMIT = 45_000  # в одном файле карты сайта может быть не больше 50 000 адресов
NEW_LIMIT = 8  # сколько новинок показывает блок на странице магазина


def encode_cursor(last_id: int) -> str:
    return base64.urlsafe_b64encode(str(last_id).encode()).decode()


def decode_cursor(cursor: str) -> int:
    try:
        value = int(base64.urlsafe_b64decode(cursor.encode()).decode())
    except (ValueError, binascii.Error):
        raise AppError("Некорректный курсор", status_code=422) from None
    if value < 0:
        raise AppError("Некорректный курсор", status_code=422)
    return value


def _injector_to_dict(injector: Injector, *, details: bool) -> dict[str, Any]:
    """Данные для кэша: только JSON-типы. Ключ картинки, а не ссылка: ссылка живёт ограниченное время."""
    data: dict[str, Any] = {
        "id": injector.id,
        "oem_number": injector.oem_number,
        "title": injector.title,
        "product_class": {
            "id": injector.product_class.id,
            "name": injector.product_class.name,
            "slug": injector.product_class.slug,
        },
        "manufacturer": {
            "id": injector.manufacturer.id,
            "name": injector.manufacturer.name,
            "slug": injector.manufacturer.slug,
        },
        "type": {"id": injector.type.id, "name": injector.type.name, "slug": injector.type.slug},
        "condition": injector.condition.value,
        "actuator": (
            {
                "id": injector.actuator.id,
                "name": injector.actuator.name,
                "slug": injector.actuator.slug,
            }
            if injector.actuator
            else None
        ),
        "price_kopecks": injector.price_kopecks,
        "cash_price_kopecks": injector.cash_price_kopecks,
        "stock": injector.stock,
        "is_new": injector.new_at is not None,
        "is_analog": injector.is_analog,
        "analogs_count": injector.analogs_count,
        "vehicle_categories": [{"id": c.id, "name": c.name} for c in injector.vehicle_categories],
        # В кэш кладутся ключи, а не ссылки: ссылка живёт ограниченное время (см. _with_image_url).
        "image_key": injector.images[0].image_key if injector.images else None,
        "image_variants": injector.images[0].has_variants if injector.images else None,
    }
    if details:
        data["description"] = injector.description
        data["engines"] = [{"id": e.id, "name": e.name} for e in injector.engines]
        data["images"] = [
            {"id": i.id, "key": i.image_key, "variants": i.has_variants} for i in injector.images
        ]
    return data


class CatalogService:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        cache: Cache,
        storage: ImageStorage,
    ) -> None:
        self._session = session
        self._settings = settings
        self._cache = cache
        self._storage = storage
        self._repo = CatalogRepository(session)

    async def _with_image_url(self, data: dict[str, Any]) -> dict[str, Any]:
        key = data.get("image_key")
        result = {**data, "image_url": None, "image_small_url": None}
        if key:
            # get: в кэше могла остаться запись прежней версии приложения, без отметки о копиях.
            urls = await self._storage.image_urls(key, data.get("image_variants"))
            result.update(image_url=urls["url"], image_small_url=urls["small_url"])
        if "analogs" in data:
            result["analogs"] = [await self._with_image_url(a) for a in data["analogs"]]
        if "images" in data:
            result["images"] = [
                {"id": i["id"], **await self._storage.image_urls(i["key"], i.get("variants"))}
                for i in data["images"]
            ]
        return result

    # ----------------------------------------------------------------------------------- чтение
    async def list_injectors(
        self, flt: InjectorFilter, cursor: str | None, limit: int
    ) -> tuple[InjectorPage, bool]:
        after_id = decode_cursor(cursor) if cursor else None
        version = await self._cache.version()
        params = json.dumps(
            {
                "k": flt.product_class,
                "m": flt.manufacturer,
                "t": flt.type,
                "c": flt.condition.value if flt.condition else None,
                "a": flt.actuator,
                "v": sorted(flt.vehicle_categories),
                "e": flt.engine_id,
                "q": flt.q,
                "after": after_id,
                "limit": limit,
            },
            sort_keys=True,
        )
        key = f"cat:v{version}:list:{hashlib.sha256(params.encode()).hexdigest()[:24]}"

        async def load() -> dict[str, Any]:
            # Берём на одну запись больше лимита: так узнаём, есть ли следующая страница, без COUNT(*).
            rows = await self._repo.list_injectors(flt, after_id, limit + 1)
            page_rows = rows[:limit]
            return {
                "items": [_injector_to_dict(r, details=False) for r in page_rows],
                "next_id": page_rows[-1].id if len(rows) > limit else None,
            }

        data, hit = await self._cache.get_or_load(key, self._settings.cache_list_ttl_seconds, load)
        items = [
            InjectorListItem.model_validate(await self._with_image_url(item))
            for item in data["items"]
        ]
        next_cursor = encode_cursor(data["next_id"]) if data["next_id"] is not None else None
        return InjectorPage(items=items, next_cursor=next_cursor), hit

    async def list_new(
        self, product_class: str | None = None
    ) -> tuple[list[InjectorListItem], bool]:
        """Новинки для блока на странице магазина (без пагинации, не больше NEW_LIMIT). Кэш сбрасывается с версией."""
        version = await self._cache.version()

        async def load() -> list[dict[str, Any]]:
            rows = await self._repo.list_new(NEW_LIMIT, product_class)
            return [_injector_to_dict(r, details=False) for r in rows]

        data, hit = await self._cache.get_or_load(
            f"cat:v{version}:new:{product_class or 'all'}",
            self._settings.cache_list_ttl_seconds,
            load,
        )
        items = [InjectorListItem.model_validate(await self._with_image_url(i)) for i in data]
        return items, hit

    async def sitemap(self) -> list[SitemapItem]:
        version = await self._cache.version()

        async def load() -> list[dict[str, Any]]:
            rows = await self._repo.sitemap(SITEMAP_LIMIT)
            return [
                {
                    "id": id_,
                    "oem_number": number,
                    "manufacturer_slug": slug,
                    "updated_at": changed.isoformat(),
                }
                for id_, number, slug, changed in rows
            ]

        data, _ = await self._cache.get_or_load(
            f"cat:v{version}:sitemap2", self._settings.cache_card_ttl_seconds, load
        )
        return [SitemapItem.model_validate(i) for i in data]

    async def get_card(self, injector_id: int) -> tuple[InjectorCard, bool]:
        version = await self._cache.version()
        key = f"cat:v{version}:inj:{injector_id}"

        async def load() -> dict[str, Any] | None:
            injector = await self._repo.get_injector(injector_id)
            if injector is None:
                return None
            data = _injector_to_dict(injector, details=True)
            # К двигателям, указанным у товара, добавляются известные по номеру детали.
            listed = {e["id"] for e in data["engines"]}
            data["engines"] += [
                {"id": e.id, "name": e.name}
                for e in await self._repo.known_engines(injector.oem_normalized)
                if e.id not in listed
            ]
            related = await self._repo.analogs_of(injector_id)
            data["analogs"] = [_injector_to_dict(i, details=False) for i in related]
            return data

        data, hit = await self._cache.get_or_load(key, self._settings.cache_card_ttl_seconds, load)
        if data is None:
            raise NotFoundError("Товар не найден")
        return InjectorCard.model_validate(await self._with_image_url(data)), hit

    async def list_vehicle_categories(self) -> list[VehicleCategoryOut]:
        rows = await self._repo.list_vehicle_categories()
        return [VehicleCategoryOut.model_validate(r) for r in rows]

    async def search_engines(self, q: str) -> list[EngineOut]:
        return [EngineOut.model_validate(e) for e in await self._repo.search_engines(q, 10)]

    async def list_classes(self) -> list[DictionaryItemOut]:
        return [DictionaryItemOut.model_validate(r) for r in await self._repo.list_classes()]

    async def list_types(self, product_class: str | None = None) -> list[DictionaryItemOut]:
        rows = await self._repo.list_types(product_class)
        return [DictionaryItemOut.model_validate(r) for r in rows]

    async def list_actuators(self, product_class: str | None = None) -> list[DictionaryItemOut]:
        rows = await self._repo.list_actuators(product_class)
        return [DictionaryItemOut.model_validate(r) for r in rows]

    async def list_manufacturers(self, product_class: str | None = None) -> list[ManufacturerOut]:
        rows = await self._repo.list_manufacturers(product_class)
        return [ManufacturerOut.model_validate(r) for r in rows]

    # ----------------------------------------------------------------------------------- изображения
    async def _locked(self, injector_id: int) -> Injector:
        """Товар (в том числе скрытый) под блокировкой строки: параллельные изменения изображений идут по очереди."""
        injector = await self._repo.get_injector(injector_id, only_active=False, for_update=True)
        if injector is None:
            raise NotFoundError("Товар не найден")
        return injector

    async def add_image(self, injector_id: int, data: bytes, content_type: str) -> None:
        """Добавляет изображение в конец. Лимит проверяется под блокировкой, поэтому его нельзя обойти параллельными загрузками."""
        extension = image_extension(data, content_type, self._settings.image_max_bytes)
        injector = await self._locked(injector_id)
        limit = self._settings.image_max_per_injector
        if len(injector.images) >= limit:
            raise ConflictError(f"Достигнут лимит изображений: {limit}")

        key = f"injectors/{injector_id}/{uuid.uuid4().hex}.{extension}"
        # Сначала файл, потом запись в БД: если загрузка упадёт, в БД не окажется ссылки на несуществующий файл.
        await self._storage.put(key, data, content_type)
        injector.images.append(InjectorImage(image_key=key, position=len(injector.images)))
        try:
            await self._session.commit()
        except Exception:
            await self._storage.delete(key)  # запись не сохранилась: файл-сирота не нужен
            raise
        await self._cache.bump_version()
        self._session.expire_all()
        log.info("injector_image_added", injector_id=injector_id)

    async def delete_image(self, injector_id: int, image_id: int) -> None:
        """Удаляет изображение и пересчитывает позиции подряд (если удалено главное, главным станет следующее).

        Повтор безопасен: если изображения уже нет, ничего не происходит. Нет самого товара: 404.
        """
        injector = await self._locked(injector_id)
        image = next((i for i in injector.images if i.id == image_id), None)
        if image is None:
            return
        key = image.image_key
        injector.images.remove(image)  # delete-orphan удалит строку при commit
        for position, remaining in enumerate(injector.images):
            remaining.position = position
        await self._session.commit()
        await self._cache.bump_version()
        # Объект удаляем после commit: если commit упадёт, ссылка в БД не окажется «висящей». Худший случай
        # обратного порядка (сбой удаления) оставляет лишний файл в S3.
        await self._storage.delete_image(key)
        self._session.expire_all()
        log.info("injector_image_deleted", injector_id=injector_id, image_id=image_id)

    async def reorder_images(self, injector_id: int, image_ids: list[int]) -> None:
        """Задаёт порядок: `image_ids` должен быть ровно перестановкой текущих изображений товара."""
        injector = await self._locked(injector_id)
        current = {i.id: i for i in injector.images}
        if len(image_ids) != len(set(image_ids)) or set(image_ids) != set(current):
            raise AppError(
                "Укажите ровно те изображения, что есть у товара, каждое один раз", status_code=422
            )
        for position, image_id in enumerate(image_ids):
            current[image_id].position = position
        await self._session.commit()
        await self._cache.bump_version()
        self._session.expire_all()
        log.info("injector_images_reordered", injector_id=injector_id)
