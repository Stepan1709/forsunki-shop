import asyncio
import time
import uuid
from email.message import EmailMessage
from typing import Any

import aiosmtplib
import pytest

from app.core.mail import SmtpMailer
from app.core.messaging.errors import PermanentError, TemporaryError
from app.modules.notifications.service import build_message, format_money, short_number


def test_format_money_groups_thousands_and_pads_kopecks() -> None:
    assert format_money(4_500_000) == "45 000,00 ₽"
    assert format_money(5) == "0,05 ₽"
    assert format_money(123_456_789) == "1 234 567,89 ₽"


def test_short_number_is_stable_and_uppercase() -> None:
    value = uuid.UUID("0a1b2c3d-1111-2222-3333-444455556666")
    assert short_number(value) == "0A1B2C3D"
    assert short_number(str(value)) == "0A1B2C3D"


def test_message_has_text_and_html_parts() -> None:
    message = build_message(
        sender="Forsunki <noreply@forsunki.local>",
        to="a@example.com",
        subject="Тема",
        template="order_cancelled",
        context={
            "number": "1",
            "total": "1",
            "order_id": "1",
            "shop_url": "http://shop",
            "shop_name": "Дизель-Сервис",
            "contacts": [],
        },
    )
    assert message.is_multipart()
    assert message.get_body(("plain",)) is not None
    assert message.get_body(("html",)) is not None
    assert "http://shop/shop" in message.get_body(("plain",)).get_content()  # type: ignore[union-attr]
    assert "Дизель-Сервис" in message.get_body(("plain",)).get_content()  # type: ignore[union-attr]  # название из настроек


# ------------------------------------------------------------------------------------ SMTP-параметры
@pytest.mark.parametrize(
    ("security", "use_tls", "start_tls"),
    [("none", False, None), ("starttls", False, True), ("tls", True, None)],
)
async def test_smtp_security_mode_is_passed_to_the_client(
    monkeypatch: pytest.MonkeyPatch, security: str, use_tls: bool, start_tls: bool | None
) -> None:
    sent: dict[str, Any] = {}

    async def fake_send(message: EmailMessage, **kwargs: Any) -> None:
        sent.update(kwargs)

    monkeypatch.setattr(aiosmtplib, "send", fake_send)
    mailer = SmtpMailer(
        "smtp.example.com", 587, 5, security=security, username="me@example.com", password="pw"
    )
    await mailer.send(EmailMessage())

    assert (sent["use_tls"], sent["start_tls"]) == (use_tls, start_tls)
    assert (sent["username"], sent["password"]) == ("me@example.com", "pw")


async def test_empty_login_is_not_sent_to_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: dict[str, Any] = {}

    async def fake_send(message: EmailMessage, **kwargs: Any) -> None:
        sent.update(kwargs)

    monkeypatch.setattr(aiosmtplib, "send", fake_send)
    await SmtpMailer("mailpit", 1025, 5, username="", password="").send(EmailMessage())

    assert sent["username"] is None
    assert sent["password"] is None


async def test_wrong_smtp_password_is_a_permanent_error(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_send(message: EmailMessage, **kwargs: Any) -> None:
        raise aiosmtplib.SMTPAuthenticationError(535, "Username and Password not accepted")

    monkeypatch.setattr(aiosmtplib, "send", fake_send)
    with pytest.raises(PermanentError):
        await SmtpMailer("smtp.example.com", 587, 5, security="starttls").send(EmailMessage())


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        # Ответы Yandex Cloud Postbox (api-ref/smtp-errors).
        (aiosmtplib.SMTPDataError(454, "Maximum sending rate exceeded"), TemporaryError),
        (aiosmtplib.SMTPAuthenticationError(454, "Temporary failure"), TemporaryError),
        (aiosmtplib.SMTPDataError(550, "5.4.5 Daily sending quota exceeded."), PermanentError),
        (
            aiosmtplib.SMTPSenderRefused(550, "5.4.1 identity not verified", "a@b.ru"),
            PermanentError,
        ),
    ],
)
async def test_postbox_answers(
    monkeypatch: pytest.MonkeyPatch, answer: Exception, expected: type[Exception]
) -> None:
    async def fake_send(message: EmailMessage, **kwargs: Any) -> None:
        raise answer

    monkeypatch.setattr(aiosmtplib, "send", fake_send)
    with pytest.raises(expected) as caught:
        await SmtpMailer("smtp", 587, 5).send(EmailMessage())
    assert str(answer.message) in str(caught.value)  # type: ignore[attr-defined]  # причина видна в DLQ


async def test_reason_hides_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_send(message: EmailMessage, **kwargs: Any) -> None:
        raise aiosmtplib.SMTPRecipientsRefused(
            [
                aiosmtplib.SMTPRecipientRefused(
                    550, "no such user <ivan@example.com>", "ivan@example.com"
                )
            ]
        )

    monkeypatch.setattr(aiosmtplib, "send", fake_send)
    with pytest.raises(PermanentError) as caught:
        await SmtpMailer("smtp", 587, 5).send(EmailMessage())
    assert "no such user" in str(caught.value)
    assert "ivan" not in str(caught.value)


async def test_letters_keep_the_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[float] = []

    async def fake_send(message: EmailMessage, **kwargs: Any) -> None:
        sent.append(time.monotonic())

    monkeypatch.setattr(aiosmtplib, "send", fake_send)
    mailer = SmtpMailer("smtp", 587, 5, min_interval=0.1)
    await asyncio.gather(*(mailer.send(EmailMessage()) for _ in range(3)))
    assert sent[2] - sent[0] >= 0.19

    crowded = SmtpMailer("smtp", 587, 5, min_interval=60)
    await crowded.send(EmailMessage())
    with pytest.raises(
        TemporaryError
    ):  # не держим соединение с БД минуту: письмо уйдёт при повторе
        await crowded.send(EmailMessage())
