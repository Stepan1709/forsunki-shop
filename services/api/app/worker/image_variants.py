"""Лёгкие копии картинок для сайта: WebP двух размеров вместо исходного PNG или JPEG на сотни килобайт.

Копии делает воркер, а не загрузка в админке: сжатие занимает процессор, и так же обрабатываются картинки, загруженные
раньше. Пока копий нет, сайт показывает исходный файл. Исходник не трогаем: он нужен для превью в мессенджерах и для
новых размеров в будущем.
"""

import asyncio
import contextlib
from io import BytesIO

import structlog
from botocore.exceptions import BotoCoreError, ClientError
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.cache import Cache
from app.core.images import VARIANT_WIDTHS, variant_key
from app.core.storage import ImageStorage
from app.modules.catalog.models import InjectorImage
from app.modules.content.models import AboutPhoto
from app.modules.content.service import ABOUT_CACHE_KEY

log = structlog.get_logger("image_variants")

_BATCH = 5  # небольшая пачка: остановка воркера ждёт её конца
_IDLE_SECONDS = 15.0
_QUALITY = 80
# Файл весит не больше 2 МБ, но распакованным может занять гигабайты, а у воркера 512 МБ памяти. Поэтому большая картинка
# сначала уменьшается до рабочего размера, а совсем огромная отклоняется (на сайте останется исходник).
_MAX_PIXELS = 25_000_000
_WORK_SIZE = 2 * max(VARIANT_WIDTHS)

Table = type[InjectorImage] | type[AboutPhoto]


def make_variants(data: bytes) -> dict[int, bytes]:
    """Ширина -> WebP. Маленькую картинку не растягиваем. ValueError, если это не картинка или она слишком велика."""
    try:
        with Image.open(BytesIO(data)) as source:
            source.draft("RGB", (_WORK_SIZE, _WORK_SIZE))  # JPEG распаковывается сразу уменьшенным
            if source.width * source.height > _MAX_PIXELS:
                raise ValueError("слишком большое изображение")
            mode = "RGBA" if source.has_transparency_data else "RGB"
            image: Image.Image = source if source.mode == mode else source.convert(mode)
            image.thumbnail((_WORK_SIZE, _WORK_SIZE))
            # Телефон сохраняет поворот в метаданных, а в копию они не попадают (вместе с координатами съёмки).
            image = ImageOps.exif_transpose(image)
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise ValueError(type(exc).__name__) from exc
    result = {}
    for width in VARIANT_WIDTHS:
        copy = image.copy()
        copy.thumbnail((width, width * 2))
        buffer = BytesIO()
        copy.save(buffer, "WEBP", quality=_QUALITY, method=6)
        result[width] = buffer.getvalue()
    return result


class ImageVariantMaker:
    def __init__(
        self, session_factory: async_sessionmaker[AsyncSession], storage: ImageStorage, cache: Cache
    ) -> None:
        self._session_factory = session_factory
        self._storage = storage
        self._cache = cache

    async def run_once(self) -> int:
        """Обрабатывает пачку картинок. Возвращает, сколько обработано."""
        products = await self._process(InjectorImage)
        photos = await self._process(AboutPhoto)
        if products:
            await self._cache.bump_version()
        if photos:
            await self._cache.delete(ABOUT_CACHE_KEY)
        return products + photos

    async def _process(self, table: Table) -> int:
        async with self._session_factory() as session:
            rows = await session.execute(
                select(table.id, table.image_key)
                .where(table.has_variants.is_(None))
                .order_by(table.id)
                .limit(_BATCH)
            )
            pending = [(row[0], row[1]) for row in rows]
        for image_id, key in pending:
            ready = await self._make(key)
            async with self._session_factory() as session:
                saved = await session.execute(
                    update(table)
                    .where(table.id == image_id)
                    .values(has_variants=ready)
                    .returning(table.id)
                )
                await session.commit()
            if saved.first() is None and ready:
                # Картинку удалили, пока делались копии: они больше никому не нужны.
                await self._storage.delete_image(key)
        return len(pending)

    async def _make(self, key: str) -> bool:
        try:
            data = await self._storage.get(key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                log.warning("image_missing", key=key)
                return False
            raise  # хранилище недоступно: попробуем в следующий раз
        try:
            variants = await asyncio.to_thread(make_variants, data)
        except ValueError as exc:
            log.warning("image_not_converted", key=key, reason=str(exc))
            return False
        for width, body in variants.items():
            await self._storage.put(variant_key(key, width), body, "image/webp")
        log.info(
            "image_converted", key=key, before=len(data), after=[len(v) for v in variants.values()]
        )
        return True

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            done = 0
            try:
                done = await self.run_once()
            except (ClientError, BotoCoreError) as exc:
                log.warning("image_storage_unavailable", error=type(exc).__name__)
            except Exception:
                log.exception("image_variants_iteration_failed")
            if done:
                continue  # есть ещё: не ждём
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), _IDLE_SECONDS)
