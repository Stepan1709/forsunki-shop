import uuid
from collections.abc import Iterable
from datetime import datetime

from sqlalchemy import select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.modules.orders.models import Order
from app.modules.orders.state import OrderStatus, PaymentMethod
from app.modules.users.models import User


class OrderRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def add(self, order: Order) -> None:
        self._session.add(order)

    async def get(self, order_id: uuid.UUID, *, user_id: uuid.UUID | None = None) -> Order | None:
        """Заказ по id. С `user_id` возвращает только заказ этого пользователя (защита от IDOR).

        populate_existing: перечитать данные из БД, даже если объект уже есть в сессии (после UPDATE статуса
        объект в памяти был бы устаревшим).
        """
        stmt = select(Order).where(Order.id == order_id).execution_options(populate_existing=True)
        if user_id is not None:
            stmt = stmt.where(Order.user_id == user_id)
        return (await self._session.execute(stmt)).scalars().unique().one_or_none()

    async def list_for_user(
        self,
        user_id: uuid.UUID,
        after: tuple[datetime, uuid.UUID] | None,
        limit: int,
    ) -> list[Order]:
        """Заказы пользователя от новых к старым. Keyset-пагинация по паре (created_at, id)."""
        stmt = select(Order).where(Order.user_id == user_id)
        if after is not None:
            # Сравнение пар: «строго раньше последнего показанного заказа».
            stmt = stmt.where(tuple_(Order.created_at, Order.id) < tuple_(*after))
        stmt = stmt.order_by(Order.created_at.desc(), Order.id.desc()).limit(limit)
        return list((await self._session.execute(stmt)).scalars().unique())

    async def transition(
        self,
        order_id: uuid.UUID,
        sources: Iterable[OrderStatus],
        target: OrderStatus,
        now: datetime,
        extra: dict[str, object] | None = None,
    ) -> bool:
        """Условная смена статуса: UPDATE ... WHERE id = :id AND status IN (:sources).

        Это и защищает от гонок и двойной обработки: из двух одновременных попыток (например, «оплачен» и
        «истёк») успешна ровно одна, вторая затронет 0 строк. Возвращает True, если статус изменён нами.
        """
        values: dict[str, object] = {"status": target, "updated_at": now, **(extra or {})}
        if target == OrderStatus.PAID:
            values["paid_at"] = now
        result = await self._session.execute(
            update(Order)
            .where(Order.id == order_id, Order.status.in_(list(sources)))
            .values(**values)
        )
        return bool(result.rowcount)  # type: ignore[attr-defined]

    async def expired_pending_ids(self, before: datetime, limit: int) -> list[uuid.UUID]:
        """id неоплаченных заказов со сроком оплаты раньше `before`. SKIP LOCKED: несколько воркеров не берут одно и то же."""
        result = await self._session.execute(
            select(Order.id)
            .where(Order.status == OrderStatus.PENDING_PAYMENT, Order.expires_at < before)
            .order_by(Order.expires_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list(result.scalars())

    # ------------------------------------------------------------------------------------ для администратора
    async def list_admin(
        self,
        after: tuple[datetime, uuid.UUID] | None,
        limit: int,
        *,
        status: OrderStatus | None,
        method: PaymentMethod | None,
    ) -> list[tuple[Order, str, str | None]]:
        """Все заказы от новых к старым: (заказ, почта заказчика, почта подтвердившего администратора)."""
        confirmer = aliased(User)
        stmt = (
            select(Order, User.email, confirmer.email)
            .join(User, User.id == Order.user_id)
            .outerjoin(confirmer, confirmer.id == Order.confirmed_by_id)
        )
        if status is not None:
            stmt = stmt.where(Order.status == status)
        if method is not None:
            stmt = stmt.where(Order.payment_method == method)
        if after is not None:
            stmt = stmt.where(tuple_(Order.created_at, Order.id) < tuple_(*after))
        stmt = stmt.order_by(Order.created_at.desc(), Order.id.desc()).limit(limit)
        rows = (await self._session.execute(stmt)).unique().all()
        return [(o, email, c_email) for o, email, c_email in rows]

    async def get_admin(self, order_id: uuid.UUID) -> tuple[Order, str, str | None] | None:
        confirmer = aliased(User)
        stmt = (
            select(Order, User.email, confirmer.email)
            .join(User, User.id == Order.user_id)
            .outerjoin(confirmer, confirmer.id == Order.confirmed_by_id)
            .where(Order.id == order_id)
            .execution_options(populate_existing=True)
        )
        row = (await self._session.execute(stmt)).unique().one_or_none()
        return None if row is None else (row[0], row[1], row[2])

    async def extend_expiry(
        self, order_id: uuid.UUID, new_expires_at: datetime, now: datetime
    ) -> bool:
        """Продлевает срок только у ожидающего оплаты заказа с оплатой при получении (условный UPDATE)."""
        result = await self._session.execute(
            update(Order)
            .where(
                Order.id == order_id,
                Order.status == OrderStatus.PENDING_PAYMENT,
                Order.payment_method == PaymentMethod.CASH,
            )
            .values(expires_at=new_expires_at, updated_at=now)
        )
        return bool(result.rowcount)  # type: ignore[attr-defined]
