"""Хранилище файлов в S3-совместимом сервисе (RustFS в dev, AWS S3 и аналоги в prod)."""

from typing import Any

import structlog
from botocore.exceptions import ClientError

from app.core.images import LARGE_WIDTH, SMALL_WIDTH, VARIANT_WIDTHS, variant_key

log = structlog.get_logger("storage")


class ImageStorage:
    """Тонкая обёртка над aioboto3-клиентом. Остальной код не знает про boto и S3-API.

    Два клиента: `client` ходит в S3 по внутреннему адресу (сеть Docker), а `signing_client` нужен только для
    подписи ссылок под ПУБЛИЧНЫМ адресом, который откроет браузер. Подпись считается локально, в сеть клиент
    при этом не обращается.
    """

    def __init__(
        self,
        client: Any,
        signing_client: Any,
        bucket: str,
        url_ttl_seconds: int,
        public_base_url: str | None = None,
    ) -> None:
        self._client = client
        self._signing_client = signing_client
        self._bucket = bucket
        self._url_ttl = url_ttl_seconds
        # Если задан, бакет читается публично и ссылки строятся без подписи (см. Settings.s3_public_read).
        self._public_base_url = public_base_url.rstrip("/") if public_base_url else None

    async def ensure_bucket(self) -> None:
        """Создаёт бакет, если его нет (идемпотентно)."""
        try:
            await self._client.head_bucket(Bucket=self._bucket)
        except ClientError:
            await self._client.create_bucket(Bucket=self._bucket)
            log.info("bucket_created", bucket=self._bucket)

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        # Ключ содержит уникальный идентификатор загрузки, поэтому содержимое по нему не меняется: можно кешировать
        # на год (браузер, CDN). Замена картинки создаёт новый ключ.
        await self._client.put_object(
            Bucket=self._bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            CacheControl="public, max-age=31536000, immutable",
        )

    async def get(self, key: str) -> bytes:
        response = await self._client.get_object(Bucket=self._bucket, Key=key)
        async with response["Body"] as body:
            data: bytes = await body.read()
        return data

    async def delete(self, key: str) -> None:
        await self._client.delete_object(Bucket=self._bucket, Key=key)

    async def delete_image(self, key: str) -> None:
        """Удаляет картинку вместе с лёгкими копиями. Копий может не быть: S3 это не считает ошибкой."""
        for name in (key, *(variant_key(key, width) for width in VARIANT_WIDTHS)):
            await self.delete(name)

    async def image_urls(self, key: str, has_variants: bool | None) -> dict[str, str | None]:
        """Исходник и лёгкие копии (None, пока их нет)."""
        return {
            "url": await self.image_url(key),
            "small_url": await self.image_url(variant_key(key, SMALL_WIDTH))
            if has_variants
            else None,
            "large_url": await self.image_url(variant_key(key, LARGE_WIDTH))
            if has_variants
            else None,
        }

    async def exists(self, key: str) -> bool:
        try:
            await self._client.head_object(Bucket=self._bucket, Key=key)
        except ClientError:
            return False
        return True

    async def image_url(self, key: str) -> str:
        """Ссылка на картинку для браузера: стабильная публичная или (для приватного бакета) подписанная."""
        if self._public_base_url:
            return f"{self._public_base_url}/{self._bucket}/{key}"
        return await self.presigned_url(key)

    async def presigned_url(self, key: str) -> str:
        """Временная ссылка на чтение. Бакет остаётся приватным, ссылка живёт `image_url_ttl_seconds`."""
        url: str = await self._signing_client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self._bucket, "Key": key},
            ExpiresIn=self._url_ttl,
        )
        return url
