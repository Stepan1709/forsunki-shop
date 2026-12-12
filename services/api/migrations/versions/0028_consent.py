"""Согласие на обработку персональных данных: дата и версия текста.

Колонки пустые у старых строк (согласие тогда не собиралось) и у аккаунтов, созданных администратором командой create-user.
Новые регистрации и заявки принимаются только с согласием, и API записывает его дату и версию.

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-12
"""

import sqlalchemy as sa
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("users", "repair_requests"):
        op.add_column(table, sa.Column("consent_at", sa.DateTime(timezone=True), nullable=True))
        op.add_column(table, sa.Column("consent_version", sa.String(length=20), nullable=True))


def downgrade() -> None:
    for table in ("repair_requests", "users"):
        op.drop_column(table, "consent_version")
        op.drop_column(table, "consent_at")
