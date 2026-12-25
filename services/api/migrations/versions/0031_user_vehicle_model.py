"""Автомобиль покупателя может ссылаться на модель из базы знаний по технике.

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-25
"""

import sqlalchemy as sa
from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_vehicles", sa.Column("vehicle_model_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        op.f("fk_user_vehicles_vehicle_model_id_vehicle_models"),
        "user_vehicles",
        "vehicle_models",
        ["vehicle_model_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_user_vehicles_vehicle_model_id_vehicle_models"),
        "user_vehicles",
        type_="foreignkey",
    )
    op.drop_column("user_vehicles", "vehicle_model_id")
