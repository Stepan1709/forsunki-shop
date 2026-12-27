"""Тексты сообщений о заказах, заявках и сбоях; создание бота по настройкам."""

import uuid

import pytest
from pydantic import SecretStr

from app.bot.texts import ABOUT, COMMANDS, DESCRIPTIONS
from app.core.config import Settings
from app.modules.orders.models import Order, OrderItem
from app.modules.orders.state import PaymentMethod
from app.modules.repair.models import RepairRequest, RequestKind
from app.modules.telegram.client import create_bot
from app.modules.telegram.messages import (
    alert_message,
    hide_contacts,
    order_message,
    request_message,
)
from app.modules.telegram.models import TelegramBot

SITE = "https://shop.example"


@pytest.mark.parametrize(
    "contact",
    [
        "+7 900 123-45-67",
        "89001234567",
        "8 (900) 123 45 67",
        "+7(900)1234567",
        "ivan.petrov@mail.ru",
    ],
)
def test_contacts_in_free_text_are_hidden(contact: str) -> None:
    hidden = hide_contacts(f"Звоните {contact}, троит")
    assert contact not in hidden
    assert "на сайте]" in hidden
    assert hidden.endswith(", троит")


@pytest.mark.parametrize(
    "text",
    ["0 445 110 183", "Bosch 0445110183", "095000-5550", "28229873", "2008 год, 250 000 км"],
)
def test_part_numbers_are_not_mistaken_for_phones(text: str) -> None:
    assert hide_contacts(text) == text


def test_order_message() -> None:
    order = Order(
        id=uuid.UUID("abcdef12-0000-0000-0000-000000000000"),
        total_kopecks=18_160_000,
        payment_method=PaymentMethod.CASH,
    )
    item = OrderItem(
        oem_number="0 445 110 183", title="Форсунка <A&B>", unit_price_kopecks=9_080_000, quantity=2
    )
    text = order_message(order, [item], SITE)
    assert "Новый заказ № ABCDEF12" in text
    assert "1. Форсунка &lt;A&amp;B&gt; (0 445 110 183): 2 шт. по 90 800 ₽" in text
    assert "Сумма: <b>181 600 ₽</b>" in text
    assert "при получении" in text
    assert f'href="{SITE}/admin/orders/{order.id}"' in text
    many = order_message(order, [item] * 25, SITE)
    assert "и ещё позиций: 5" in many


def test_request_messages_have_no_personal_data() -> None:
    common = {"id": uuid.uuid4(), "name": "Иван Петров", "phone": "+79001234567", "email": "i@x.ru"}
    repair = request_message(
        RepairRequest(
            **common,
            kind=RequestKind.REPAIR,
            vehicle="BMW X5",
            injector="Bosch <1>",
            description="Троит. Тел. 89001234567",
        ),
        SITE,
    )
    assert "#ремонт" in repair
    assert "Автомобиль: BMW X5" in repair
    assert "Bosch &lt;1&gt;" in repair
    assert "Проблема: Троит. Тел. [телефон на сайте]" in repair
    assert f"kind=repair#request-{common['id']}" in repair
    part = request_message(
        RepairRequest(
            **common, kind=RequestKind.PART, part_name="ТНВД", part_article="0445010", quantity=2
        ),
        SITE,
    )
    assert "#товар" in part
    assert "Количество: 2" in part
    assert "Автомобиль" not in part
    for text in (repair, part):
        for private in ("Иван", "9001234567", "i@x.ru"):
            assert private not in text


def test_long_description_fits_telegram_limit() -> None:
    request = RepairRequest(
        id=uuid.uuid4(), kind=RequestKind.REPAIR, vehicle="&" * 200, description="ы" * 5000
    )
    assert len(request_message(request, SITE)) < 4096


def test_alert_message() -> None:
    alert = {
        "labels": {"alertname": "ApiDown"},
        "annotations": {"summary": "Магазин <лежит>", "action": "Проверьте логи"},
    }
    payload = {"status": "firing", "commonLabels": {"severity": "critical"}, "alerts": [alert]}
    text = alert_message(payload, SITE)
    assert text.startswith("🔴 <b>Сбой</b>\n#сбой")
    assert "• Магазин &lt;лежит&gt;" in text
    assert "Проверьте логи" in text
    resolved = alert_message({**payload, "status": "resolved"}, SITE)
    assert "Восстановлено" in resolved
    assert "Проверьте логи" not in resolved
    assert "Внимание" in alert_message({**payload, "commonLabels": {}}, SITE)


def test_every_command_is_explained_and_texts_fit_limits() -> None:
    for kind in TelegramBot:
        assert all(f"/{command}" in ABOUT[kind] for command in COMMANDS[kind])
        assert len(DESCRIPTIONS[kind]) <= 512


def test_bot_is_optional_and_malformed_token_does_not_stop_the_process(settings: Settings) -> None:
    assert create_bot(settings, TelegramBot.STATS) is None
    broken = settings.model_copy(update={"telegram_bot_token": SecretStr("не токен")})
    assert create_bot(broken, TelegramBot.STATS) is None
