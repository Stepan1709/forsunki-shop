import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.modules.users.models import UserRole


class TelegramBot(enum.StrEnum):
    STATS = "stats"  # статистика и сообщения о сбоях
    ORDERS = "orders"  # новые заказы и заявки


# Кого пускает бот. Роль проверяется при каждой отправке, а не только при подключении.
BOT_ROLES: dict[TelegramBot, frozenset[UserRole]] = {
    TelegramBot.STATS: frozenset({UserRole.ADMIN}),
    TelegramBot.ORDERS: frozenset({UserRole.ADMIN, UserRole.MASTER}),
}


class TelegramLink(Base):
    """Чат Telegram, подключённый сотрудником к боту. Имени и телефона из Telegram не храним: хватает id чата."""

    __tablename__ = "telegram_links"

    bot: Mapped[str] = mapped_column(String(10), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    chat_id: Mapped[int] = mapped_column(BigInteger)
    # Сообщения о сбоях (бот статистики): каждый включает и выключает себе командами /logs_on и /logs_off.
    alerts_enabled: Mapped[bool] = mapped_column(default=True, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("bot", "chat_id"),
        CheckConstraint("bot IN ('stats', 'orders')", name="bot_known"),
    )
