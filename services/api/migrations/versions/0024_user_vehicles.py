"""Автомобили пользователя («Мои автомобили»): марка, модель, необязательный двигатель.

Двигатель из справочника (engine_id) или текстом (engine_text), не оба сразу. Год выпуска и VIN не хранятся.

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-02
"""

import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_vehicles",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("make", sa.String(length=60), nullable=False),
        sa.Column("model", sa.String(length=60), nullable=False),
        sa.Column("engine_id", sa.Integer(), nullable=True),
        sa.Column("engine_text", sa.String(length=100), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "engine_id IS NULL OR engine_text IS NULL",
            name=op.f("ck_user_vehicles_engine_id_or_text"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_user_vehicles_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["engine_id"],
            ["engines.id"],
            name=op.f("fk_user_vehicles_engine_id_engines"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_vehicles")),
    )
    op.create_index(
        "ix_user_vehicles_user_created", "user_vehicles", ["user_id", "created_at", "id"]
    )


def downgrade() -> None:
    op.drop_index("ix_user_vehicles_user_created", table_name="user_vehicles")
    op.drop_table("user_vehicles")
