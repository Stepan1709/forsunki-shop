"""Типы техники: к какой технике относится форсунка (легковые, грузовые, спецтехника...).

Таблица vehicle_categories ведётся администратором (добавить, переименовать, удалить, порядок) и связь
injector_vehicle_categories «многие ко многим»: одна форсунка может подходить к нескольким типам техники.
Начальный набор значений добавляется здесь же, чтобы фильтр не был пустым; у существующих товаров типов
техники нет, администратор проставляет их сам.

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-24
"""

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

INITIAL = [
    "Легковые",
    "Лёгкие коммерческие",
    "Грузовые",
    "Автобусы",
    "Спецтехника",
    "Сельхозтехника",
]


def upgrade() -> None:
    categories = op.create_table(
        "vehicle_categories",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_vehicle_categories")),
        sa.UniqueConstraint("name", name=op.f("uq_vehicle_categories_name")),
    )
    op.create_table(
        "injector_vehicle_categories",
        sa.Column("injector_id", sa.Integer(), nullable=False),
        sa.Column("category_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["injector_id"],
            ["injectors.id"],
            name=op.f("fk_injector_vehicle_categories_injector_id_injectors"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["vehicle_categories.id"],
            name=op.f("fk_injector_vehicle_categories_category_id_vehicle_categories"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "injector_id", "category_id", name=op.f("pk_injector_vehicle_categories")
        ),
    )
    op.create_index(
        "ix_injector_vehicle_categories_category_id",
        "injector_vehicle_categories",
        ["category_id"],
    )
    op.bulk_insert(categories, [{"name": n, "position": i} for i, n in enumerate(INITIAL, start=1)])


def downgrade() -> None:
    op.drop_index(
        "ix_injector_vehicle_categories_category_id", table_name="injector_vehicle_categories"
    )
    op.drop_table("injector_vehicle_categories")
    op.drop_table("vehicle_categories")
