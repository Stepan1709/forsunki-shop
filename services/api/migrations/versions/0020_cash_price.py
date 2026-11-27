"""Цена товара при оплате при получении.

Колонка необязательна: у существующих товаров её нет, и при любом способе оплаты действует обычная цена.
Ограничение в БД: цена за наличные не выше обычной.

Revision ID: 0020
Revises: 0019
Create Date: 2026-11-28
"""

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("injectors", sa.Column("cash_price_kopecks", sa.Integer(), nullable=True))
    op.create_check_constraint(
        op.f("ck_injectors_cash_price_valid"),
        "injectors",
        "cash_price_kopecks IS NULL OR (cash_price_kopecks >= 0 AND cash_price_kopecks <= price_kopecks)",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_injectors_cash_price_valid"), "injectors", type_="check")
    op.drop_column("injectors", "cash_price_kopecks")
