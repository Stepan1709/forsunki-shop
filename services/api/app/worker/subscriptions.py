"""Подписки воркера: какая очередь на какие события и каким обработчиком обслуживается."""

from aiogram import Bot

from app.core.config import Settings
from app.core.mail import Mailer
from app.core.messaging.consumer import Handler, Subscription
from app.core.messaging.topology import DelayQueueSpec, QueueSpec
from app.modules.orders.service import EXPIRE_DELAY_KEY
from app.modules.payments.gateway import PaymentGateway
from app.worker.notification_handlers import (
    make_email_code_handler,
    make_order_accepted_handler,
    make_order_cancelled_handler,
    make_password_reset_handler,
    make_repair_mail_handler,
    make_repair_ready_handler,
)
from app.worker.payment_handlers import make_create_payment_handler, make_expire_order_handler
from app.worker.telegram_handlers import (
    NOTIFY_KEY,
    make_telegram_fanout_handler,
    make_telegram_notify_handler,
)

# Очереди писем, которых больше нет: воркер удаляет их при старте.
RETIRED_QUEUES = ("notifications.order_expired", "notifications.order_payment_failed")

EXPIRE_KEY = "order.expire"  # ключ, под которым сообщение возвращается из очереди с задержкой


def build_subscriptions(
    settings: Settings,
    gateway: PaymentGateway,
    mailer: Mailer,
    orders_bot: Bot | None = None,
) -> list[Subscription]:
    delays = tuple(settings.consumer_retry_delays_seconds)

    def notification(name: str, key: str, handler: Handler) -> Subscription:
        # Имя очереди: <подписчик>.<источник>_<событие>. У каждого письма своя очередь и свой inbox-ключ.
        return Subscription(
            spec=QueueSpec(name=name, routing_keys=(key,), retry_delays_seconds=delays),
            handler=handler,
        )

    return [
        Subscription(
            spec=QueueSpec(
                name="notifications.user_registered",
                routing_keys=("user.registered", "user.email_code_requested"),
                retry_delays_seconds=delays,
            ),
            handler=make_email_code_handler(settings, mailer),
        ),
        notification(
            "notifications.password_reset",
            "user.password_reset_requested",
            make_password_reset_handler(settings, mailer),
        ),
        # «Заказ принят» приходит один раз: при оплате при получении сразу, при онлайн-оплате после неё.
        notification(
            "notifications.order_paid",
            "order.paid",
            make_order_accepted_handler(settings, mailer, method="online"),
        ),
        notification(
            "notifications.order_cash_created",
            "order.created",
            make_order_accepted_handler(settings, mailer, method="cash"),
        ),
        notification(
            "notifications.order_cancelled",
            "order.cancelled",
            make_order_cancelled_handler(settings, mailer),
        ),
        notification(
            "notifications.repair_ready",
            "repair.completed",
            make_repair_ready_handler(settings, mailer),
        ),
        notification(
            "notifications.repair_master",
            "repair.requested",
            make_repair_mail_handler(settings, mailer, to_master=True),
        ),
        notification(
            "notifications.repair_customer",
            "repair.requested",
            make_repair_mail_handler(settings, mailer, to_master=False),
        ),
        notification(
            "telegram.order_created",
            "order.created",
            make_telegram_fanout_handler("order", "order_id"),
        ),
        notification(
            "telegram.repair_requested",
            "repair.requested",
            make_telegram_fanout_handler("request", "request_id"),
        ),
        notification(NOTIFY_KEY, NOTIFY_KEY, make_telegram_notify_handler(settings, orders_bot)),
        Subscription(
            spec=QueueSpec(
                name="payments.order_created",
                routing_keys=("order.created",),
                retry_delays_seconds=delays,
            ),
            handler=make_create_payment_handler(settings, gateway),
        ),
        Subscription(
            spec=QueueSpec(
                name="orders.order_expire",
                routing_keys=(EXPIRE_KEY,),
                retry_delays_seconds=delays,
            ),
            handler=make_expire_order_handler(settings),
        ),
    ]


def build_delay_queues(settings: Settings) -> list[DelayQueueSpec]:
    """Очередь с задержкой для истечения заказов: TTL равен сроку, отведённому на оплату."""
    return [
        DelayQueueSpec(
            name="orders.expire_delay",
            bind_key=EXPIRE_DELAY_KEY,
            dead_letter_key=EXPIRE_KEY,
            ttl_seconds=settings.order_payment_ttl_minutes * 60,
        )
    ]
