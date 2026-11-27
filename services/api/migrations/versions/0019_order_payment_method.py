"""Способ оплаты заказа (онлайн или при получении) и кто подтвердил оплату.

У существующих заказов способ «online». Колонка confirmed_by_id заполняется только когда администратор вручную
подтвердил оплату наличными или переводом при получении.

Revision ID: 0019
Revises: 0018
Create Date: 2026-11-27
"""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

payment_method = sa.Enum("online", "cash", name="payment_method")


def upgrade() -> None:
    payment_method.create(op.get_bind(), checkfirst=True)
    op.add_column(
        "orders",
        sa.Column("payment_method", payment_method, server_default="online", nullable=False),
    )
    op.add_column("orders", sa.Column("confirmed_by_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_orders_confirmed_by_id_users"),
        "orders",
        "users",
        ["confirmed_by_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_orders_confirmed_by_id_users"), "orders", type_="foreignkey")
    op.drop_column("orders", "confirmed_by_id")
    op.drop_column("orders", "payment_method")
    payment_method.drop(op.get_bind(), checkfirst=True)
