"""Новинки: injectors.new_at.

Колонка new_at (когда товар отмечен новинкой; NULL значит «не новинка») и частичный индекс для блока «Новинки»:
в нём только отмеченные товары, отсортированные от недавно отмеченных. У существующих товаров колонка пустая.

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-24
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("injectors", sa.Column("new_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        "ix_injectors_new_at",
        "injectors",
        [sa.text("new_at DESC")],
        postgresql_where=sa.text("new_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_injectors_new_at", table_name="injectors")
    op.drop_column("injectors", "new_at")
