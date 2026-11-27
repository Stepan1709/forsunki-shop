"""Типы форсунок и приводы клапана становятся справочниками (таблицами), которые ведёт администратор.

Раньше это были enum в БД (injector_type, injector_actuator): новое значение требовало миграции. Теперь это таблицы
injector_types и injector_actuators, а у товара внешние ключи type_id и actuator_id. Начальные значения те же, что были
в enum, существующие товары переносятся на них без потери данных. Производители уже были таблицей.

Откат возвращает enum: значения, добавленные администратором и не входящие в исходный набор, заменяются на первое
исходное (для типа) или очищаются (для привода): в enum их не хранить.

Revision ID: 0021
Revises: 0020
Create Date: 2026-11-29
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None

TYPES = [("common_rail", "Common Rail"), ("pump_injector", "Насос-форсунка")]
ACTUATORS = [("electromagnetic", "Электромагнитная"), ("piezo", "Пьезо")]


def _dictionary(name: str) -> None:
    op.create_table(
        name,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("slug", sa.String(length=100), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{name}")),
        sa.UniqueConstraint("name", name=op.f(f"uq_{name}_name")),
        sa.UniqueConstraint("slug", name=op.f(f"uq_{name}_slug")),
    )


def upgrade() -> None:
    _dictionary("injector_types")
    _dictionary("injector_actuators")
    for table_name, rows in (("injector_types", TYPES), ("injector_actuators", ACTUATORS)):
        table = sa.table(
            table_name,
            sa.column("name", sa.String),
            sa.column("slug", sa.String),
            sa.column("position", sa.Integer),
        )
        op.bulk_insert(
            table,
            [
                {"name": name, "slug": slug, "position": position}
                for position, (slug, name) in enumerate(rows)
            ],
        )

    op.add_column("injectors", sa.Column("type_id", sa.Integer(), nullable=True))
    op.add_column("injectors", sa.Column("actuator_id", sa.Integer(), nullable=True))
    op.execute(
        "UPDATE injectors SET type_id = (SELECT id FROM injector_types WHERE slug = injectors.type::text)"
    )
    op.execute(
        "UPDATE injectors SET actuator_id = "
        "(SELECT id FROM injector_actuators WHERE slug = injectors.actuator::text) "
        "WHERE actuator IS NOT NULL"
    )
    op.alter_column("injectors", "type_id", nullable=False)
    op.create_foreign_key(
        op.f("fk_injectors_type_id_injector_types"),
        "injectors",
        "injector_types",
        ["type_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        op.f("fk_injectors_actuator_id_injector_actuators"),
        "injectors",
        "injector_actuators",
        ["actuator_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.drop_index("ix_injectors_type", table_name="injectors")
    op.drop_index("ix_injectors_actuator", table_name="injectors")
    op.drop_column("injectors", "type")
    op.drop_column("injectors", "actuator")
    op.execute("DROP TYPE injector_type")
    op.execute("DROP TYPE injector_actuator")
    op.create_index("ix_injectors_type_id", "injectors", ["type_id"])
    op.create_index("ix_injectors_actuator_id", "injectors", ["actuator_id"])


def downgrade() -> None:
    type_enum = postgresql.ENUM(
        "common_rail", "pump_injector", name="injector_type", create_type=False
    )
    actuator_enum = postgresql.ENUM(
        "electromagnetic", "piezo", name="injector_actuator", create_type=False
    )
    type_enum.create(op.get_bind(), checkfirst=True)
    actuator_enum.create(op.get_bind(), checkfirst=True)
    op.add_column("injectors", sa.Column("type", type_enum, nullable=True))
    op.add_column("injectors", sa.Column("actuator", actuator_enum, nullable=True))
    # Значения вне исходного набора в enum не хранятся: тип становится common_rail, привод очищается.
    op.execute(
        "UPDATE injectors SET type = COALESCE("
        "(SELECT slug FROM injector_types WHERE id = injectors.type_id "
        "AND slug IN ('common_rail', 'pump_injector')), 'common_rail')::injector_type"
    )
    op.execute(
        "UPDATE injectors SET actuator = (SELECT slug FROM injector_actuators "
        "WHERE id = injectors.actuator_id AND slug IN ('electromagnetic', 'piezo'))::injector_actuator"
    )
    op.alter_column("injectors", "type", nullable=False)
    op.drop_index("ix_injectors_type_id", table_name="injectors")
    op.drop_index("ix_injectors_actuator_id", table_name="injectors")
    op.drop_constraint(op.f("fk_injectors_type_id_injector_types"), "injectors", type_="foreignkey")
    op.drop_constraint(
        op.f("fk_injectors_actuator_id_injector_actuators"), "injectors", type_="foreignkey"
    )
    op.drop_column("injectors", "type_id")
    op.drop_column("injectors", "actuator_id")
    op.drop_table("injector_actuators")
    op.drop_table("injector_types")
    op.create_index("ix_injectors_type", "injectors", ["type"])
    op.create_index("ix_injectors_actuator", "injectors", ["actuator"])
