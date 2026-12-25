"""Решение администратора по строке базы знаний: подтвердить спорную или скрыть ошибочную.

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-26
"""

import sqlalchemy as sa
from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None

_TABLES = ("engine_parts", "vehicle_model_engines")


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(table, sa.Column("review", sa.String(10), nullable=True))
        op.add_column(table, sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True))
        op.add_column(table, sa.Column("reviewed_by", sa.Uuid(), nullable=True))
        op.create_foreign_key(
            op.f(f"fk_{table}_reviewed_by_users"),
            table,
            "users",
            ["reviewed_by"],
            ["id"],
            ondelete="SET NULL",
        )
        op.create_check_constraint(
            op.f(f"ck_{table}_review_known"), table, "review IN ('confirmed', 'hidden')"
        )


def downgrade() -> None:
    for table in _TABLES:
        op.drop_constraint(op.f(f"ck_{table}_review_known"), table, type_="check")
        op.drop_constraint(op.f(f"fk_{table}_reviewed_by_users"), table, type_="foreignkey")
        for column in ("reviewed_by", "reviewed_at", "review"):
            op.drop_column(table, column)
