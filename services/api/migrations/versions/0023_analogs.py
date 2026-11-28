"""Аналоги товаров: симметричная связь и признак «аналог».

Пара хранится один раз в порядке injector_id < analog_id (CHECK), искать нужно в обе стороны. У существующих товаров
признак is_analog = false (оригинал), связей нет: администратор задаёт аналоги в форме товара.

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-01
"""

import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "injectors",
        sa.Column("is_analog", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.create_table(
        "injector_analogs",
        sa.Column("injector_id", sa.Integer(), nullable=False),
        sa.Column("analog_id", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "injector_id < analog_id", name=op.f("ck_injector_analogs_analog_pair_ordered")
        ),
        sa.ForeignKeyConstraint(
            ["injector_id"],
            ["injectors.id"],
            name=op.f("fk_injector_analogs_injector_id_injectors"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["analog_id"],
            ["injectors.id"],
            name=op.f("fk_injector_analogs_analog_id_injectors"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("injector_id", "analog_id", name=op.f("pk_injector_analogs")),
    )
    op.create_index("ix_injector_analogs_analog_id", "injector_analogs", ["analog_id"])


def downgrade() -> None:
    op.drop_index("ix_injector_analogs_analog_id", table_name="injector_analogs")
    op.drop_table("injector_analogs")
    op.drop_column("injectors", "is_analog")
