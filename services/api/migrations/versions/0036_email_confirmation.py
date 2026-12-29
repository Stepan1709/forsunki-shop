"""Подтверждение почты кодом из письма.

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-29
"""

import sqlalchemy as sa
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("email_verified_at", sa.DateTime(timezone=True)))
    # Аккаунты, созданные до появления кода, считаем подтверждёнными (решение владельца): их не удалят и не попросят код.
    op.execute("UPDATE users SET email_verified_at = now()")
    op.create_index(
        op.f("ix_users_unverified_created"),
        "users",
        ["created_at"],
        postgresql_where=sa.text("email_verified_at IS NULL"),
    )
    op.create_table(
        "email_codes",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("nonce", sa.Uuid(), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_email_codes")),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_email_codes_user_id_users"),
            ondelete="CASCADE",
        ),
    )


def downgrade() -> None:
    op.drop_table("email_codes")
    op.drop_index(op.f("ix_users_unverified_created"), table_name="users")
    op.drop_column("users", "email_verified_at")
