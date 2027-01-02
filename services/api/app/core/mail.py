"""Отправка писем: интерфейс `Mailer` и SMTP-реализация.

Бизнес-код зависит только от интерфейса: в dev письма принимает Mailpit, в проде будет SMTP-сервис провайдера.
Ошибки отправки сразу переводятся на язык очереди сообщений:
  TemporaryError - сервер недоступен или занят (повторить позже);
  PermanentError - сервер отказал окончательно (адрес не существует, письмо отвергнуто): повтор не поможет.
"""

import asyncio
import re
import time
from email.message import EmailMessage
from typing import Protocol

import aiosmtplib

from app.core.config import Settings
from app.core.messaging.errors import PermanentError, TemporaryError

_ADDRESS = re.compile(r"[^\s<>]+@[^\s<>]+")
# Дольше письмо своей очереди не ждёт: обработчик держит соединение с БД, поэтому вернётся через паузу повтора.
_MAX_WAIT_SECONDS = 10.0


def _reason(code: int, exc: Exception) -> str:
    """Код и ответ сервера (по нему видно, например, что кончилась суточная квота). Адреса вырезаются: текст попадает
    в логи и в DLQ."""
    answer = " ".join(str(getattr(exc, "message", "")).split())
    return _ADDRESS.sub("<адрес>", f"{code} {answer}").strip()[:200]


class Mailer(Protocol):
    async def send(self, message: EmailMessage) -> None: ...


class SmtpMailer:
    """Один SMTP-сеанс на письмо: писем мало, а долгоживущее соединение пришлось бы переоткрывать при обрывах."""

    def __init__(
        self,
        host: str,
        port: int,
        timeout: float,
        *,
        security: str = "none",
        username: str | None = None,
        password: str | None = None,
        min_interval: float = 0.0,
    ) -> None:
        self._host = host
        self._port = port
        self._timeout = timeout
        self._security = security
        self._username = username or None
        self._password = password or None
        self._min_interval = min_interval
        self._next_slot = 0.0

    async def _wait_turn(self) -> None:
        """Не чаще одного письма за `min_interval`: провайдер ограничивает скорость, а заявка даёт два письма разом."""
        now = time.monotonic()
        wait = self._next_slot - now
        if wait > _MAX_WAIT_SECONDS:
            raise TemporaryError("слишком много писем подряд, отправим позже")
        self._next_slot = max(now, self._next_slot) + self._min_interval
        if wait > 0:
            await asyncio.sleep(wait)

    async def send(self, message: EmailMessage) -> None:
        await self._wait_turn()
        try:
            await aiosmtplib.send(
                message,
                hostname=self._host,
                port=self._port,
                timeout=self._timeout,
                # tls: шифрование с первого байта (порт 465); start_tls: переход на TLS командой STARTTLS (587).
                # None оставляет aiosmtplib поведение по умолчанию (без шифрования, для Mailpit).
                use_tls=self._security == "tls",
                start_tls=True if self._security == "starttls" else None,
                username=self._username,
                password=self._password,
            )
        except aiosmtplib.SMTPAuthenticationError as exc:
            if exc.code < 500:  # 454: сервер просит подождать, с ключом всё в порядке
                raise TemporaryError(
                    f"SMTP временно не принял вход: {_reason(exc.code, exc)}"
                ) from exc
            # Неверный логин или пароль не починится повтором: письмо в DLQ с понятной причиной, а не бесконечные
            # попытки (и блокировка аккаунта у провайдера). Исключение выше по списку, чем общий SMTPException.
            raise PermanentError(f"SMTP не принял логин: {_reason(exc.code, exc)}") from exc
        except (
            aiosmtplib.SMTPRecipientsRefused,
            aiosmtplib.SMTPSenderRefused,
            aiosmtplib.SMTPDataError,
        ) as exc:
            # Отказ по существу письма. Код 5xx окончательный, 4xx (например, «попробуйте позже») временный.
            if isinstance(exc, aiosmtplib.SMTPRecipientsRefused) and exc.recipients:
                refusal: Exception = exc.recipients[
                    0
                ]  # у «всех адресатов отказано» ответ лежит в первом отказе
            else:
                refusal = exc
            code = int(getattr(refusal, "code", 0) or 0)
            reason = _reason(code, refusal)
            if 500 <= code < 600:
                raise PermanentError(f"SMTP отклонил письмо: {reason}") from exc
            raise TemporaryError(f"SMTP временно отклонил письмо: {reason}") from exc
        except (aiosmtplib.SMTPException, OSError, TimeoutError) as exc:
            raise TemporaryError(f"SMTP недоступен: {type(exc).__name__}") from exc


def build_mailer(settings: Settings) -> SmtpMailer:
    return SmtpMailer(
        settings.smtp_host,
        settings.smtp_port,
        settings.smtp_timeout_seconds,
        security=settings.smtp_security,
        username=settings.smtp_username,
        password=settings.smtp_password_value,
        min_interval=settings.smtp_min_interval_seconds,
    )
