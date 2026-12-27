"""Отправка сообщений и картинок ботом Telegram.

Токен бота входит в адрес запроса (так устроен Bot API), а адреса попадают в логи httpx и в спаны трассировки. Поэтому
запросы к Telegram не логирует httpx, не видит трассировка, а в тексте ошибки адреса нет.
"""

import json
import logging

import httpx
from opentelemetry.instrumentation.utils import suppress_instrumentation


class TelegramError(Exception):
    """Сообщение не отправлено. Текст ошибки безопасен для лога: ни адреса, ни токена в нём нет."""


class _HideBotUrl(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return "/bot" not in record.getMessage()


_hide_bot_url = _HideBotUrl()


class TelegramClient:
    def __init__(self, http: httpx.AsyncClient, api_url: str, token: str, chat_id: str) -> None:
        self._http = http
        self._base = f"{api_url.rstrip('/')}/bot{token}"
        self._chat_id = chat_id
        logging.getLogger("httpx").addFilter(_hide_bot_url)  # повторное добавление ничего не меняет

    async def send_message(self, html: str) -> None:
        await self._call(
            "sendMessage",
            {
                "chat_id": self._chat_id,
                "text": html,
                "parse_mode": "HTML",
                "link_preview_options": json.dumps({"is_disabled": True}),
            },
        )

    async def send_photos(self, photos: list[bytes], caption: str) -> None:
        """Альбом из 2–10 картинок PNG; подпись видна под альбомом."""
        media = [{"type": "photo", "media": f"attach://photo{i}"} for i in range(len(photos))]
        media[0]["caption"] = caption
        await self._call(
            "sendMediaGroup",
            {"chat_id": self._chat_id, "media": json.dumps(media, ensure_ascii=False)},
            files={
                f"photo{i}": (f"chart{i}.png", data, "image/png") for i, data in enumerate(photos)
            },
        )

    async def _call(
        self,
        method: str,
        data: dict[str, str],
        files: dict[str, tuple[str, bytes, str]] | None = None,
    ) -> None:
        try:
            with suppress_instrumentation():
                response = await self._http.post(
                    f"{self._base}/{method}", data=data, files=files, timeout=60.0
                )
        except httpx.HTTPError as exc:
            # from None: исходная ошибка хранит запрос вместе с адресом.
            raise TelegramError(f"{method}: {type(exc).__name__}") from None
        if response.status_code != 200:
            try:
                reason = str(response.json().get("description", ""))
            except ValueError:
                reason = ""
            raise TelegramError(f"{method}: {response.status_code} {reason}".strip())
