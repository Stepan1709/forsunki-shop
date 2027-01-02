"""Тексты сообщений о заказах, заявках и сбоях (HTML для Telegram).

Имени, телефона и почты клиента в сообщениях нет: они остаются на сайте, сообщение ведёт туда по ссылке.
"""

import re
from collections.abc import Sequence
from html import escape
from typing import Any

from app.modules.orders.models import Order, OrderItem
from app.modules.orders.state import PaymentMethod
from app.modules.repair.models import RepairRequest, RequestKind
from app.modules.stats.telegram_report import money

_MAX_ROWS = 20  # у сообщения Telegram предел 4096 символов
_MAX_TEXT = 1200

# Клиент может вписать контакты прямо в описание. Номер: +7, 7 или 8 и ещё десять цифр. Артикулы вида 0 445 110 183
# под это правило не попадают.
_PHONE = re.compile(r"(?<![\d-])(?:\+\s?7|7|8)(?:[\s\-()]*\d){10}(?!\d)")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def hide_contacts(text: str) -> str:
    return _EMAIL.sub("[почта на сайте]", _PHONE.sub("[телефон на сайте]", text))


def _free_text(text: str) -> str:
    clean = hide_contacts(text.strip())
    return escape(clean[:_MAX_TEXT] + "…" if len(clean) > _MAX_TEXT else clean)


def _link(url: str) -> str:
    return f'<a href="{escape(url)}">Открыть на сайте</a>'


def order_message(order: Order, items: Sequence[OrderItem], site_url: str) -> str:
    lines = [f"🛒 <b>Новый заказ № {str(order.id)[:8].upper()}</b>", "#заказ", ""]
    lines += [
        f"{n}. {escape(i.title)} ({escape(i.oem_number)}): {i.quantity} шт."
        f" по {money(i.unit_price_kopecks)}"
        for n, i in enumerate(items[:_MAX_ROWS], start=1)
    ]
    if len(items) > _MAX_ROWS:
        lines.append(f"и ещё позиций: {len(items) - _MAX_ROWS}")
    payment = "при получении" if order.payment_method is PaymentMethod.CASH else "онлайн"
    lines += [
        "",
        f"Сумма: <b>{money(order.total_kopecks)}</b>",
        f"Оплата: {payment}",
        "",
        _link(f"{site_url}/admin/orders/{order.id}"),
    ]
    return "\n".join(lines)


def request_message(request: RepairRequest, site_url: str) -> str:
    is_repair = request.kind is RequestKind.REPAIR
    lines = (
        ["🔧 <b>Заявка на ремонт</b>", "#ремонт", ""]
        if is_repair
        else ["📦 <b>Заявка на товар</b>", "#товар", ""]
    )
    fields = [
        ("Товар", request.part_name),
        ("Производитель", request.part_manufacturer),
        ("Артикул", request.part_article),
        ("Количество", str(request.quantity) if request.quantity else None),
        ("Автомобиль", request.vehicle),
        ("Форсунка или узел", request.injector),
        ("Проблема" if is_repair else "Комментарий", request.description),
    ]
    lines += [f"{label}: {_free_text(value)}" for label, value in fields if value]
    if request.created_by is not None:
        lines += ["", "Записал сотрудник со слов клиента"]
    url = f"{site_url}/admin/repair/requests?kind={request.kind.value}#request-{request.id}"
    return "\n".join([*lines, "", _link(url)])


def alert_message(payload: dict[str, Any], site_url: str) -> str:
    """Сообщение о сбое из запроса Alertmanager. Тот же вид, что у шаблона deploy/alertmanager/telegram.tmpl."""
    firing = payload.get("status") == "firing"
    if not firing:
        title = "🟢 <b>Восстановлено</b>"
    elif payload.get("commonLabels", {}).get("severity") == "critical":
        title = "🔴 <b>Сбой</b>"
    else:
        title = "🟡 <b>Внимание</b>"
    lines = [title, "#сбой", ""]
    alerts = payload.get("alerts", [])
    for alert in alerts[:_MAX_ROWS]:
        notes = alert.get("annotations", {})
        name = alert.get("labels", {}).get("alertname", "")
        lines.append(f"• {escape(notes.get('summary') or name)}")
        if firing and notes.get("action"):
            lines.append(f"  <i>{escape(notes['action'])}</i>")
    if len(alerts) > _MAX_ROWS:
        lines.append(f"и ещё: {len(alerts) - _MAX_ROWS}")
    return "\n".join([*lines, "", escape(site_url)])
