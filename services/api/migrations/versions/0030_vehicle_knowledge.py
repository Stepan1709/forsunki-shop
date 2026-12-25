"""База знаний по технике: модели, их двигатели, детали двигателя и номера автопроизводителей.

Таблица engines дополняется необязательными колонками: у двигателей, заведённых раньше, они пустые.

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-25
"""

import sqlalchemy as sa
from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None

_CONFIDENCE = "confidence IN ('high', 'medium', 'low')"
_ENGINE_COLUMNS: list[tuple[str, sa.types.TypeEngine[object]]] = [
    ("key", sa.String(100)),
    ("brand", sa.String(60)),
    ("code", sa.String(60)),
    ("variant", sa.String(300)),
    ("displacement", sa.String(20)),
    ("power_hp", sa.String(60)),
    ("fuel_system", sa.String(60)),
    ("system_maker", sa.String(60)),
    ("year_from", sa.Integer()),
    ("year_to", sa.Integer()),
    ("aliases", sa.String(300)),
    ("source_url", sa.String(500)),
]


def upgrade() -> None:
    for name, type_ in _ENGINE_COLUMNS:
        op.add_column("engines", sa.Column(name, type_, nullable=True))
    op.create_unique_constraint(op.f("uq_engines_key"), "engines", ["key"])

    op.create_table(
        "vehicle_models",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("key", sa.String(100), nullable=False, unique=True),
        sa.Column("make", sa.String(60), nullable=False),
        sa.Column("model", sa.String(60), nullable=False),
        sa.Column("generation", sa.String(60)),
        sa.Column("body_code", sa.String(60)),
        sa.Column("year_from", sa.Integer()),
        sa.Column("year_to", sa.Integer()),
        sa.Column("category", sa.String(20), nullable=False),
        sa.Column("source_url", sa.String(500), nullable=False),
        sa.CheckConstraint(
            "category IN ('passenger', 'light_commercial', 'truck', 'bus', 'construction', 'agricultural')",
            name=op.f("ck_vehicle_models_category_known"),
        ),
    )
    op.create_index("ix_vehicle_models_make_model", "vehicle_models", ["make", "model"])

    op.create_table(
        "vehicle_model_engines",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "vehicle_model_id",
            sa.Integer(),
            sa.ForeignKey("vehicle_models.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "engine_id",
            sa.Integer(),
            sa.ForeignKey("engines.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("trade_name", sa.String(60), nullable=False, server_default=""),
        sa.Column("power_hp", sa.String(60), nullable=False, server_default=""),
        sa.Column("year_from", sa.Integer()),
        sa.Column("year_to", sa.Integer()),
        sa.Column("confidence", sa.String(10), nullable=False),
        sa.Column("source_url", sa.String(500), nullable=False),
        sa.Column("note", sa.String(500)),
        sa.UniqueConstraint(
            "vehicle_model_id",
            "engine_id",
            "trade_name",
            "power_hp",
            name="uq_vehicle_model_engines_variant",
        ),
        sa.CheckConstraint(_CONFIDENCE, name=op.f("ck_vehicle_model_engines_confidence_known")),
    )
    op.create_index("ix_vehicle_model_engines_engine_id", "vehicle_model_engines", ["engine_id"])

    op.create_table(
        "engine_parts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "engine_id",
            sa.Integer(),
            sa.ForeignKey("engines.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("manufacturer", sa.String(60), nullable=False),
        sa.Column("part_number", sa.String(64), nullable=False),
        sa.Column("part_normalized", sa.String(64), nullable=False),
        sa.Column("actuator", sa.String(20)),
        sa.Column("fits_note", sa.String(300)),
        sa.Column("is_original", sa.Boolean(), nullable=False),
        sa.Column("replaced_by", sa.String(64)),
        sa.Column("parent_part_number", sa.String(64)),
        sa.Column("confidence", sa.String(10), nullable=False),
        sa.Column("source_url", sa.String(500), nullable=False),
        sa.Column("source_url_2", sa.String(500)),
        sa.Column("note", sa.String(500)),
        sa.UniqueConstraint("engine_id", "part_normalized", name="uq_engine_parts_engine_part"),
        sa.CheckConstraint(
            "kind IN ('injector', 'high_pressure_pump', 'unit_pump', 'nozzle', 'control_valve', 'other')",
            name=op.f("ck_engine_parts_kind_known"),
        ),
        sa.CheckConstraint(_CONFIDENCE, name=op.f("ck_engine_parts_confidence_known")),
    )
    op.create_index("ix_engine_parts_part_normalized", "engine_parts", ["part_normalized"])

    op.create_table(
        "part_cross_numbers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("manufacturer", sa.String(60), nullable=False),
        sa.Column("part_number", sa.String(64), nullable=False),
        sa.Column("part_normalized", sa.String(64), nullable=False),
        sa.Column("oe_brand", sa.String(60), nullable=False),
        sa.Column("oe_number", sa.String(64), nullable=False),
        sa.Column("oe_normalized", sa.String(64), nullable=False),
        sa.Column("confidence", sa.String(10), nullable=False),
        sa.Column("source_url", sa.String(500), nullable=False),
        sa.UniqueConstraint(
            "part_normalized", "oe_brand", "oe_normalized", name="uq_part_cross_numbers_pair"
        ),
        sa.CheckConstraint(_CONFIDENCE, name=op.f("ck_part_cross_numbers_confidence_known")),
    )
    op.create_index("ix_part_cross_numbers_oe_normalized", "part_cross_numbers", ["oe_normalized"])


def downgrade() -> None:
    op.drop_table("part_cross_numbers")
    op.drop_table("engine_parts")
    op.drop_table("vehicle_model_engines")
    op.drop_table("vehicle_models")
    op.drop_constraint(op.f("uq_engines_key"), "engines", type_="unique")
    for name, _ in reversed(_ENGINE_COLUMNS):
        op.drop_column("engines", name)
