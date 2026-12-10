"""Ссылки на картинки: публичный бакет даёт стабильную ссылку без подписи, приватный подписанную."""

from typing import Any

from app.core.storage import ImageStorage


class SigningClient:
    def __init__(self) -> None:
        self.calls = 0

    async def generate_presigned_url(self, operation: str, **kwargs: Any) -> str:
        self.calls += 1
        return f"https://signed.example/{kwargs['Params']['Key']}?X-Amz-Signature=abc"


class RecordingClient:
    def __init__(self) -> None:
        self.put_kwargs: dict[str, Any] = {}

    async def put_object(self, **kwargs: Any) -> None:
        self.put_kwargs = kwargs


async def test_public_read_builds_a_stable_url_without_signing() -> None:
    signing = SigningClient()
    storage = ImageStorage(
        object(),
        signing,
        "forsunki-images",
        3600,
        public_base_url="https://storage.yandexcloud.net/",
    )
    url = await storage.image_url("injectors/1/abc.png")
    assert url == "https://storage.yandexcloud.net/forsunki-images/injectors/1/abc.png"
    assert "?" not in url
    assert signing.calls == 0
    assert (
        await storage.image_url("injectors/1/abc.png") == url
    )  # одна и та же ссылка при каждом запросе


async def test_private_bucket_keeps_presigned_urls() -> None:
    signing = SigningClient()
    storage = ImageStorage(object(), signing, "forsunki-images", 3600)
    url = await storage.image_url("injectors/1/abc.png")
    assert url.startswith("https://signed.example/injectors/1/abc.png?")
    assert signing.calls == 1


async def test_uploads_are_cacheable_for_a_year() -> None:
    client = RecordingClient()
    storage = ImageStorage(client, object(), "forsunki-images", 3600)
    await storage.put("injectors/1/abc.png", b"data", "image/png")
    cache = client.put_kwargs["CacheControl"]
    assert "max-age=31536000" in cache
    assert "immutable" in cache
