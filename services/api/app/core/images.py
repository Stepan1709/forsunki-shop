"""Проверка загружаемых картинок (товары, фото мастерской): тип, размер и содержимое файла."""

from app.core.errors import AppError

# Допустимые картинки: тип -> (расширение, начало файла). Заявленному Content-Type доверять нельзя
# (его присылает клиент), поэтому проверяем ещё и «магические байты» самого файла.
_IMAGE_TYPES: dict[str, tuple[str, bytes]] = {
    "image/jpeg": ("jpg", b"\xff\xd8\xff"),
    "image/png": ("png", b"\x89PNG\r\n\x1a\n"),
    "image/webp": ("webp", b"RIFF"),
}


def image_extension(data: bytes, content_type: str, max_bytes: int) -> str:
    """Расширение для ключа в S3 или ошибка 413/415, если файл не подходит."""
    spec = _IMAGE_TYPES.get(content_type)
    if spec is None:
        raise AppError("Допустимы только JPEG, PNG и WebP", status_code=415)
    extension, signature = spec
    if len(data) > max_bytes:
        raise AppError("Файл слишком большой", status_code=413)
    if not data.startswith(signature) or (content_type == "image/webp" and data[8:12] != b"WEBP"):
        raise AppError("Содержимое файла не соответствует его типу", status_code=415)
    return extension


# Лёгкие копии картинок (WebP), которые показывает сайт: плитка в списке и крупное изображение на странице.
SMALL_WIDTH, LARGE_WIDTH = VARIANT_WIDTHS = (480, 1200)


def variant_key(key: str, width: int) -> str:
    """Ключ копии рядом с исходником: `about/abc.png` -> `about/abc.w480.webp`."""
    return f"{key.rpartition('.')[0]}.w{width}.webp"
