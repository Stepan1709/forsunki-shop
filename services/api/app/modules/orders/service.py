"""Оформление, отмена и смена статуса заказа."""

import base64
import binascii
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.events import EventSink
from app.core.idempotency import IdempotentResult, fingerprint, run_idempotent
from app.modules.cart.repository import CartRepository
from app.modules.catalog.repository import CatalogRepository
from app.modules.orders.models import Order, OrderItem
from app.modules.orders.repository import OrderRepository
from app.modules.orders.schemas import (
    AdminOrderOut,
    AdminOrderPage,
    ExtendIn,
    OrderOut,
    OrderPage,
)
from app.modules.orders.state import (
    EVENT_FOR_STATUS,
    STOCK_RELEASING,
    InvalidTransitionError,
    OrderStatus,
    PaymentMethod,
    sources_for,
)
from app.modules.site_settings.service import SiteSettingsService

log = structlog.get_logger("orders")

DEFAULT_LIMIT = 20
MAX_LIMIT = 100
EXPIRE_DELAY_KEY = "order.expire.delay"  # ключ, под которым событие попадает в очередь с задержкой


def encode_cursor(created_at: datetime, order_id: uuid.UUID) -> str:
    return base64.urlsafe_b64encode(f"{created_at.isoformat()}|{order_id}".encode()).decode()


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        created, order_id = raw.split("|")
        return datetime.fromisoformat(created), uuid.UUID(order_id)
    except (ValueError, binascii.Error):
        raise AppError("Некорректный курсор", status_code=422) from None


def _event_payload(order: Order, *, with_items: bool = False) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "order_id": str(order.id),
        "user_id": str(order.user_id),
        "status": order.status.value,
        "total_kopecks": order.total_kopecks,
        "currency": order.currency,
        "payment_method": order.payment_method.value,
        "expires_at": order.expires_at.isoformat(),
    }
    if with_items:
        payload["items"] = [
            {"injector_id": i.injector_id, "quantity": i.quantity} for i in order.items
        ]
    return payload


class OrderService:
    def __init__(self, session: AsyncSession, settings: Settings, events: EventSink) -> None:
        self._session = session
        self._settings = settings
        self._events = events
        self._orders = OrderRepository(session)
        self._cart = CartRepository(session)
        self._catalog = CatalogRepository(session)

    # ------------------------------------------------------------------------------------ оформление
    async def checkout(
        self, user_id: uuid.UUID, key: str, method: PaymentMethod = PaymentMethod.ONLINE
    ) -> IdempotentResult:
        # Онлайн-заказ считает отпечаток как раньше (старые ключи остаются валидными); способ «при получении»
        # входит в отпечаток, поэтому тот же ключ с другим способом оплаты даёт ошибку, а не чужой заказ.
        parts: tuple[object, ...] = ("POST", "/orders", user_id)
        if method is not PaymentMethod.ONLINE:
            parts += (method.value,)
        return await run_idempotent(
            self._session,
            user_id=user_id,
            key=key,
            request_hash=fingerprint(*parts),
            operation=lambda: self._create_order(user_id, method),
        )

    async def _require_method_enabled(self, method: PaymentMethod) -> None:
        """Админ может отключить способ оплаты (раздел «Расширение → Настройки сайта»). Проверка стоит внутри
        идемпотентной операции: повтор запроса по уже созданному заказу вернёт его и после отключения способа."""
        flags = await SiteSettingsService(self._session).public()
        if not flags.online_payment_enabled and not flags.cash_payment_enabled:
            raise ConflictError("Оформление заказов временно приостановлено.")
        enabled = (
            flags.online_payment_enabled
            if method is PaymentMethod.ONLINE
            else flags.cash_payment_enabled
        )
        if not enabled:
            raise ConflictError(
                "Данный способ оплаты сейчас недоступен, пожалуйста, выберите другой."
            )

    async def _create_order(
        self, user_id: uuid.UUID, method: PaymentMethod
    ) -> tuple[int, dict[str, Any]]:
        """Всё в одной транзакции: резерв, заказ, очистка корзины, событие. Любая ошибка откатывает всё."""
        await self._require_method_enabled(method)
        lines = await self._cart.lines(user_id)
        if not lines:
            raise AppError("Корзина пуста", status_code=422)

        items: list[OrderItem] = []
        for line in lines:  # порядок по id товара (см. CartRepository.lines)
            snapshot = await self._catalog.reserve_stock(line.injector_id, line.quantity)
            if snapshot is None:
                # Откат всей транзакции вернёт и уже зарезервированные позиции: частичных заказов не бывает.
                raise ConflictError(
                    f"Недостаточно товара на складе: {line.injector.oem_number} "
                    f"(запрошено {line.quantity})"
                )
            items.append(
                OrderItem(
                    injector_id=line.injector_id,
                    oem_number=snapshot.oem_number,
                    title=snapshot.title,
                    # Фиксируем ту цену, которую клиент реально платит: при получении это цена за наличные
                    # (если она задана), иначе обычная. Позже изменение каталога заказ не затронет.
                    unit_price_kopecks=(
                        snapshot.cash_price_kopecks
                        if method is PaymentMethod.CASH and snapshot.cash_price_kopecks is not None
                        else snapshot.price_kopecks
                    ),
                    quantity=line.quantity,
                )
            )

        now = datetime.now(UTC)
        # Срок: онлайн это минуты на оплату, при получении это дни (менеджер связывается с клиентом).
        lifetime = (
            timedelta(days=self._settings.order_cash_ttl_days)
            if method is PaymentMethod.CASH
            else timedelta(minutes=self._settings.order_payment_ttl_minutes)
        )
        order = Order(
            user_id=user_id,
            payment_method=method,
            status=OrderStatus.PENDING_PAYMENT,
            total_kopecks=sum(i.unit_price_kopecks * i.quantity for i in items),
            currency="RUB",
            created_at=now,
            updated_at=now,
            expires_at=now + lifetime,
            items=items,
        )
        self._orders.add(order)
        await self._session.flush()
        await self._events.publish("order.created", _event_payload(order, with_items=True))
        # Отложенное истечение: событие попадёт в очередь с TTL (см. worker), по истечении срока оплаты вернётся
        # как order.expire, и неоплаченный заказ будет закрыт, а товар возвращён на склад.
        # Для оплаты при получении отложенного сообщения нет: срок в днях и его можно продлить, поэтому заказ закрывает
        # страховочный обход (sweeper) по текущему expires_at из БД.
        if method is PaymentMethod.ONLINE:
            await self._events.publish(EXPIRE_DELAY_KEY, {"order_id": str(order.id)})
        await self._cart.clear(user_id)
        await self._session.flush()
        log.info("order_created", order_id=str(order.id), user_id=str(user_id))
        return 201, OrderOut.model_validate(order).model_dump(mode="json")

    # ------------------------------------------------------------------------------------ отмена
    async def cancel(self, user_id: uuid.UUID, order_id: uuid.UUID, key: str) -> IdempotentResult:
        return await run_idempotent(
            self._session,
            user_id=user_id,
            key=key,
            request_hash=fingerprint("POST", f"/orders/{order_id}/cancel", user_id),
            operation=lambda: self._cancel(user_id, order_id),
        )

    async def _cancel(self, user_id: uuid.UUID, order_id: uuid.UUID) -> tuple[int, dict[str, Any]]:
        order = await self._orders.get(order_id, user_id=user_id)
        if order is None:
            raise NotFoundError("Заказ не найден")  # чужой заказ неотличим от несуществующего
        await self.change_status(order_id, OrderStatus.CANCELLED)
        refreshed = await self._orders.get(order_id, user_id=user_id)
        if refreshed is None:
            raise NotFoundError("Заказ не найден")
        return 200, OrderOut.model_validate(refreshed).model_dump(mode="json")

    # ------------------------------------------------------------------------------------ смена статуса
    async def apply_transition(self, order_id: uuid.UUID, target: OrderStatus) -> bool:
        """Системная смена статуса (оплата, истечение, отказ платежа). Возвращает True, если статус изменён.

        Повтор того же перехода безопасен и возвращает False: событие может прийти дважды.
        """
        changed = await self.change_status(order_id, target)
        await self._session.commit()
        return changed

    async def change_status(self, order_id: uuid.UUID, target: OrderStatus) -> bool:
        now = datetime.now(UTC)
        if not await self._orders.transition(order_id, sources_for(target), target, now):
            current = await self._orders.get(order_id)
            if current is None:
                raise NotFoundError("Заказ не найден")
            if current.status == target:
                return False  # уже в нужном статусе: повтор, ничего не делаем
            raise InvalidTransitionError(current.status, target)

        order = await self._orders.get(order_id)
        if (
            order is None
        ):  # заказ удалили между шагами: невозможно при RESTRICT, но не прячем это за assert
            raise NotFoundError("Заказ не найден")
        if target in STOCK_RELEASING:
            # Возврат на склад выполняется только тем, кто реально сменил статус (условный UPDATE выше),
            # поэтому при гонке двух отмен товар вернётся ровно один раз.
            for item in order.items:  # уже отсортированы по injector_id
                await self._catalog.release_stock(item.injector_id, item.quantity)
        await self._events.publish(EVENT_FOR_STATUS[target], _event_payload(order))
        log.info("order_status_changed", order_id=str(order_id), status=target.value)
        return True

    # ------------------------------------------------------------------------------------ чтение
    async def get(self, user_id: uuid.UUID, order_id: uuid.UUID) -> OrderOut:
        order = await self._orders.get(order_id, user_id=user_id)
        if order is None:
            raise NotFoundError("Заказ не найден")
        return OrderOut.model_validate(order)

    async def history(self, user_id: uuid.UUID, cursor: str | None, limit: int) -> OrderPage:
        after = decode_cursor(cursor) if cursor else None
        rows = await self._orders.list_for_user(user_id, after, limit + 1)
        page = rows[:limit]
        next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if len(rows) > limit else None
        return OrderPage(items=[OrderOut.model_validate(o) for o in page], next_cursor=next_cursor)

    async def expire_if_pending(self, order_id: uuid.UUID) -> bool:
        """Закрывает неоплаченный заказ по истечении срока. Коммит выполняет вызывающий код.

        Заказ мог уже быть оплачен, отменён или закрыт: это не ошибка, истечение просто ничего не делает.
        """
        order = await self._orders.get(order_id)
        if (
            order is not None
            and order.payment_method is PaymentMethod.CASH
            and order.expires_at > datetime.now(UTC)
        ):
            # Срок заказа с оплатой при получении продлили: преждевременное истечение не выполняем.
            log.info("order_expiry_postponed", order_id=str(order_id))
            return False
        try:
            changed = await self.change_status(order_id, OrderStatus.EXPIRED)
        except InvalidTransitionError as exc:
            log.info("order_not_expirable", order_id=str(order_id), status=exc.current.value)
            return False
        except NotFoundError:
            log.warning("order_to_expire_not_found", order_id=str(order_id))
            return False
        return changed

    async def expired_pending_ids(self, grace_seconds: float, limit: int) -> list[uuid.UUID]:
        """Заказы, у которых срок оплаты давно вышел, а статус всё ещё PENDING_PAYMENT (для страховочного обхода)."""
        return await self._orders.expired_pending_ids(
            datetime.now(UTC) - timedelta(seconds=grace_seconds), limit
        )

    # ------------------------------------------------------------------------------------ администратор
    async def admin_list(
        self,
        cursor: str | None,
        limit: int,
        *,
        status: OrderStatus | None,
        method: PaymentMethod | None,
    ) -> AdminOrderPage:
        after = decode_cursor(cursor) if cursor else None
        rows = await self._orders.list_admin(after, limit + 1, status=status, method=method)
        page = rows[:limit]
        next_cursor = (
            encode_cursor(page[-1][0].created_at, page[-1][0].id) if len(rows) > limit else None
        )
        return AdminOrderPage(items=[_admin_out(*row) for row in page], next_cursor=next_cursor)

    async def admin_get(self, order_id: uuid.UUID) -> AdminOrderOut:
        row = await self._orders.get_admin(order_id)
        if row is None:
            raise NotFoundError("Заказ не найден")
        return _admin_out(*row)

    async def extend(self, order_id: uuid.UUID, payload: ExtendIn) -> AdminOrderOut:
        """Продлевает срок заказа с оплатой при получении: на N дней от текущего срока или до даты."""
        order = await self._orders.get(order_id)
        if order is None:
            raise NotFoundError("Заказ не найден")
        if order.payment_method is not PaymentMethod.CASH:
            raise ConflictError("Срок можно менять только у заказа с оплатой при получении")
        now = datetime.now(UTC)
        if payload.until is not None:
            target = payload.until if payload.until.tzinfo else payload.until.replace(tzinfo=UTC)
        elif payload.add_days is not None:
            target = order.expires_at + timedelta(days=payload.add_days)
        else:  # валидатор ExtendIn этого не допускает; ветка нужна для типов
            raise AppError("Укажите add_days или until", status_code=422)
        limit = order.created_at + timedelta(days=self._settings.order_cash_max_days)
        if target <= now:
            raise AppError("Срок должен быть в будущем", status_code=422)
        if target > limit:
            raise AppError(
                f"Срок не может быть позже {self._settings.order_cash_max_days} дней от создания заказа",
                status_code=422,
            )
        if not await self._orders.extend_expiry(order_id, target, now):
            raise ConflictError("Заказ уже не ожидает оплаты")
        await self._session.commit()
        log.info("order_extended", order_id=str(order_id), expires_at=target.isoformat())
        return await self.admin_get(order_id)

    async def confirm_cash_payment(self, order_id: uuid.UUID, admin_id: uuid.UUID) -> AdminOrderOut:
        """Администратор подтверждает, что деньги получены при передаче товара. Заказ становится PAID."""
        order = await self._orders.get(order_id)
        if order is None:
            raise NotFoundError("Заказ не найден")
        if order.payment_method is not PaymentMethod.CASH:
            raise ConflictError("Вручную подтверждается только оплата при получении")
        now = datetime.now(UTC)
        # Условный UPDATE: оплачен ровно один раз, а закрытый заказ (истёк, отменён) оплатить нельзя (409).
        if await self._orders.transition(
            order_id,
            sources_for(OrderStatus.PAID),
            OrderStatus.PAID,
            now,
            {"confirmed_by_id": admin_id},
        ):
            refreshed = await self._orders.get(order_id)
            if refreshed is not None:
                await self._events.publish("order.paid", _event_payload(refreshed))
            log.info("order_cash_confirmed", order_id=str(order_id), admin_id=str(admin_id))
        elif order.status is not OrderStatus.PAID:
            raise InvalidTransitionError(order.status, OrderStatus.PAID)
        await self._session.commit()
        return await self.admin_get(order_id)


def _admin_out(order: Order, user_email: str, confirmed_by_email: str | None) -> AdminOrderOut:
    base = OrderOut.model_validate(order).model_dump()
    return AdminOrderOut(
        **base,
        user_id=order.user_id,
        user_email=user_email,
        confirmed_by_email=confirmed_by_email,
    )
