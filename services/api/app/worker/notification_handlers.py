"""Обработчики событий для писем.

Одно письмо на событие обеспечивает inbox consumer'а: повторная доставка того же message_id обработчик не вызывает.
Остаётся узкое окно: SMTP принял письмо, а процесс упал до commit'а inbox. Тогда сообщение придёт снова и письмо
уйдёт второй раз. Полностью закрыть его нельзя (отправка и БД не образуют общей транзакции), поэтому выбран
режим «лучше дважды, чем ни разу», как и везде в системе.

У каждого получателя своя очередь и свой inbox-ключ: если письмо клиенту не ушло и сообщение повторяется,
мастер не получит свою копию второй раз.
"""

from typing import Literal

from app.core.config import Settings
from app.core.mail import Mailer
from app.core.messaging.consumer import Handler, MessageContext
from app.modules.notifications.service import NotificationService


def make_email_code_handler(settings: Settings, mailer: Mailer) -> Handler:
    """Код подтверждения почты: после регистрации и по кнопке «Отправить ещё раз»."""

    async def handler(ctx: MessageContext) -> None:
        if "nonce" not in ctx.data:
            return  # аккаунт создан администратором, подтверждать нечего
        service = NotificationService(ctx.session, settings, mailer)
        await service.email_code(ctx.uuid("user_id"), ctx.uuid("nonce"))

    return handler


def make_password_reset_handler(settings: Settings, mailer: Mailer) -> Handler:
    async def handler(ctx: MessageContext) -> None:
        service = NotificationService(ctx.session, settings, mailer)
        await service.password_reset(ctx.uuid("user_id"), ctx.uuid("nonce"))

    return handler


def make_order_accepted_handler(
    settings: Settings, mailer: Mailer, *, method: Literal["online", "cash"]
) -> Handler:
    """Письмо «заказ принят». Подписчиков два, и каждый отвечает за свой способ оплаты: order.created для оплаты при
    получении, order.paid для онлайн-оплаты. Чужой способ пропускается, поэтому второго письма не бывает
    (подтверждение денег администратором тоже публикует order.paid)."""

    async def handler(ctx: MessageContext) -> None:
        if ctx.data.get("payment_method") != method:
            return
        service = NotificationService(ctx.session, settings, mailer)
        await service.order_accepted(ctx.uuid("order_id"))

    return handler


def make_order_cancelled_handler(settings: Settings, mailer: Mailer) -> Handler:
    async def handler(ctx: MessageContext) -> None:
        service = NotificationService(ctx.session, settings, mailer)
        await service.order_cancelled(ctx.uuid("order_id"))

    return handler


def make_repair_ready_handler(settings: Settings, mailer: Mailer) -> Handler:
    async def handler(ctx: MessageContext) -> None:
        service = NotificationService(ctx.session, settings, mailer)
        await service.repair_ready(ctx.uuid("job_id"))

    return handler


def make_repair_mail_handler(settings: Settings, mailer: Mailer, *, to_master: bool) -> Handler:
    async def handler(ctx: MessageContext) -> None:
        service = NotificationService(ctx.session, settings, mailer)
        request_id = ctx.uuid("request_id")
        if to_master:
            await service.repair_to_master(request_id)
        else:
            await service.repair_to_customer(request_id)

    return handler
