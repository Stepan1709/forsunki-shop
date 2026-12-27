"""Подключение сотрудников к ботам Telegram; отчёты отмечаются отдельно для каждого получателя.

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-27
"""

import sqlalchemy as sa
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None

_PK = "pk_report_deliveries"


def upgrade() -> None:
    op.create_table(
        "telegram_links",
        sa.Column("bot", sa.String(10), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("alerts_enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("bot", "user_id", name=op.f("pk_telegram_links")),
        sa.UniqueConstraint("bot", "chat_id", name=op.f("uq_telegram_links_bot")),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_telegram_links_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("bot IN ('stats', 'orders')", name=op.f("ck_telegram_links_bot_known")),
    )
    op.create_index(op.f("ix_telegram_links_user_id"), "telegram_links", ["user_id"])
    # 0: чат владельца из настроек сервера. Уже отправленные отчёты уходили именно туда.
    op.add_column(
        "report_deliveries",
        sa.Column("chat_id", sa.BigInteger(), server_default="0", nullable=False),
    )
    op.drop_constraint(op.f(_PK), "report_deliveries", type_="primary")
    op.create_primary_key(op.f(_PK), "report_deliveries", ["kind", "period_end", "part", "chat_id"])


def downgrade() -> None:
    op.execute("DELETE FROM report_deliveries WHERE chat_id <> 0")
    op.drop_constraint(op.f(_PK), "report_deliveries", type_="primary")
    op.create_primary_key(op.f(_PK), "report_deliveries", ["kind", "period_end", "part"])
    op.drop_column("report_deliveries", "chat_id")
    op.drop_table("telegram_links")
