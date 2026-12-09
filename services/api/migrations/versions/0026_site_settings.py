"""Настройки сайта: переключатели способов оплаты.

Онлайн-оплата на свежей базе выключена (эквайринг ещё не подключён, сайт запускается с оплатой при получении),
оплата при получении включена. Админ меняет их в «Расширение → Настройки сайта».

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-09
"""

import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    table = op.create_table(
        "site_settings",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("value", sa.Boolean(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_site_settings_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_site_settings")),
    )
    op.bulk_insert(
        table,
        [
            {"key": "online_payment_enabled", "value": False},
            {"key": "cash_payment_enabled", "value": True},
        ],
    )


def downgrade() -> None:
    op.drop_table("site_settings")
