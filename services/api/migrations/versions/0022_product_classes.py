"""Классы товаров (форсунки, ТНВД...): у класса свои типы и приводы, производители связаны с классами.

Что меняется:
- таблица product_classes, начальный класс «Форсунки» (все существующие товары, типы и приводы переходят в него);
- injector_types и injector_actuators получают class_id, название и slug уникальны в пределах класса, а не глобально;
- injectors.class_id (обязателен);
- class_manufacturers: какие производители относятся к классу (существующие производители привязаны к «Форсункам»).

Откат возможен, пока класс один: объединить типы и приводы нескольких классов в глобально уникальные нельзя.

Revision ID: 0022
Revises: 0021
Create Date: 2026-11-30
"""

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


# Существующие строки переходят в первый (единственный) класс «Форсунки».
_BACKFILL = {
    "injector_types": "UPDATE injector_types SET class_id = (SELECT id FROM product_classes ORDER BY id LIMIT 1)",
    "injector_actuators": "UPDATE injector_actuators SET class_id = (SELECT id FROM product_classes ORDER BY id LIMIT 1)",
    "injectors": "UPDATE injectors SET class_id = (SELECT id FROM product_classes ORDER BY id LIMIT 1)",
}


def _add_class_id(table: str) -> None:
    op.add_column(table, sa.Column("class_id", sa.Integer(), nullable=True))
    op.execute(_BACKFILL[table])
    op.alter_column(table, "class_id", nullable=False)
    op.create_foreign_key(
        op.f(f"fk_{table}_class_id_product_classes"),
        table,
        "product_classes",
        ["class_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def upgrade() -> None:
    op.create_table(
        "product_classes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_classes")),
        sa.UniqueConstraint("name", name=op.f("uq_product_classes_name")),
        sa.UniqueConstraint("slug", name=op.f("uq_product_classes_slug")),
    )
    op.bulk_insert(
        sa.table(
            "product_classes",
            sa.column("name", sa.String),
            sa.column("slug", sa.String),
            sa.column("position", sa.Integer),
        ),
        [{"name": "Форсунки", "slug": "injectors", "position": 0}],
    )

    for table, short in (
        ("injector_types", "injector_types"),
        ("injector_actuators", "injector_actuators"),
    ):
        _add_class_id(table)
        op.drop_constraint(op.f(f"uq_{table}_name"), table, type_="unique")
        op.drop_constraint(op.f(f"uq_{table}_slug"), table, type_="unique")
        op.create_unique_constraint(f"uq_{short}_class_name", table, ["class_id", "name"])
        op.create_unique_constraint(f"uq_{short}_class_slug", table, ["class_id", "slug"])

    _add_class_id("injectors")
    op.create_index("ix_injectors_class_id", "injectors", ["class_id"])

    op.create_table(
        "class_manufacturers",
        sa.Column("class_id", sa.Integer(), nullable=False),
        sa.Column("manufacturer_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["class_id"],
            ["product_classes.id"],
            name=op.f("fk_class_manufacturers_class_id_product_classes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["manufacturer_id"],
            ["manufacturers.id"],
            name=op.f("fk_class_manufacturers_manufacturer_id_manufacturers"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("class_id", "manufacturer_id", name=op.f("pk_class_manufacturers")),
    )
    op.create_index(
        "ix_class_manufacturers_manufacturer_id", "class_manufacturers", ["manufacturer_id"]
    )
    op.execute(
        "INSERT INTO class_manufacturers (class_id, manufacturer_id) "
        "SELECT (SELECT id FROM product_classes ORDER BY id LIMIT 1), id FROM manufacturers"
    )


def downgrade() -> None:
    classes = op.get_bind().execute(sa.text("SELECT count(*) FROM product_classes")).scalar_one()
    if classes > 1:
        raise RuntimeError(
            "Откат невозможен, пока в системе больше одного класса товаров: "
            "типы и приводы разных классов нельзя сделать глобально уникальными. Удалите лишние классы."
        )
    op.drop_table("class_manufacturers")
    op.drop_index("ix_injectors_class_id", table_name="injectors")
    op.drop_constraint(
        op.f("fk_injectors_class_id_product_classes"), "injectors", type_="foreignkey"
    )
    op.drop_column("injectors", "class_id")
    for table in ("injector_actuators", "injector_types"):
        op.drop_constraint(f"uq_{table}_class_slug", table, type_="unique")
        op.drop_constraint(f"uq_{table}_class_name", table, type_="unique")
        op.create_unique_constraint(op.f(f"uq_{table}_name"), table, ["name"])
        op.create_unique_constraint(op.f(f"uq_{table}_slug"), table, ["slug"])
        op.drop_constraint(op.f(f"fk_{table}_class_id_product_classes"), table, type_="foreignkey")
        op.drop_column(table, "class_id")
    op.drop_table("product_classes")
