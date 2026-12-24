"""Фотографии мастерской на странице «О нас»: файл в S3, подпись и порядок показа.

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-25
"""

import sqlalchemy as sa
from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "about_photos",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("image_key", sa.String(length=255), nullable=False, unique=True),
        sa.Column("caption", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )


def downgrade() -> None:
    op.drop_table("about_photos")
