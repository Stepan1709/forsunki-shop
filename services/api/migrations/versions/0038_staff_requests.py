"""Имя и телефон в аккаунте, автор заявки, созданной сотрудником.

Revision ID: 0038
Revises: 0037
Create Date: 2027-01-02
"""

import sqlalchemy as sa
from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("name", sa.String(100)))
    op.add_column("users", sa.Column("phone", sa.String(32)))
    op.add_column("users", sa.Column("phone_normalized", sa.String(16)))
    op.add_column("repair_requests", sa.Column("created_by", sa.Uuid()))
    op.create_foreign_key(
        op.f("fk_repair_requests_created_by_users"),
        "repair_requests",
        "users",
        ["created_by"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_column("repair_requests", "created_by")
    op.drop_column("users", "phone_normalized")
    op.drop_column("users", "phone")
    op.drop_column("users", "name")
