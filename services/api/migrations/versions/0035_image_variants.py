"""Лёгкие копии картинок (WebP): отметка, готовы ли они.

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-28
"""

import sqlalchemy as sa
from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None

_TABLES = ("injector_images", "about_photos")


def upgrade() -> None:
    for table in _TABLES:
        # NULL: воркер ещё не обработал; уже загруженные картинки он обработает сам.
        op.add_column(table, sa.Column("has_variants", sa.Boolean(), nullable=True))
        op.create_index(
            op.f(f"ix_{table}_pending_variants"),
            table,
            ["id"],
            postgresql_where=sa.text("has_variants IS NULL"),
        )


def downgrade() -> None:
    for table in _TABLES:
        op.drop_index(op.f(f"ix_{table}_pending_variants"), table_name=table)
        op.drop_column(table, "has_variants")
