"""Статические файлы с вечным кешем: в адрес входит отпечаток содержимого (`app.css?v=1a2b3c4d`).

Файл изменился, значит, изменился адрес, и браузер скачает новый; иначе он вообще не обращается к серверу. Без отпечатка
(старые ссылки, иконки) кеш короткий.
"""

import hashlib
from functools import lru_cache
from pathlib import Path

from fastapi.staticfiles import StaticFiles
from starlette.responses import Response
from starlette.types import Scope

STATIC = Path(__file__).parent / "static"


@lru_cache(maxsize=256)
def _fingerprint(path: Path, _modified: int) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:10]


def static_url(name: str) -> str:
    path = STATIC / name
    try:
        version = _fingerprint(path, path.stat().st_mtime_ns)
    except FileNotFoundError:  # стили собираются в образе: при запуске из исходников их нет
        return f"/static/{name}"
    return f"/static/{name}?v={version}"


class CachedStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            versioned = scope["query_string"].startswith(b"v=")
            response.headers["Cache-Control"] = (
                "public, max-age=31536000, immutable" if versioned else "public, max-age=86400"
            )
        return response
