"""Несколько изображений у форсунки: таблица injector_images вместо колонки injectors.image_key.

Было одно изображение (колонка image_key). Теперь до нескольких, с порядком показа (position, 0 это главное).
Существующие изображения переносятся с позицией 0, затем колонка удаляется: два источника правды не нужны.
Откат возвращает колонку и кладёт в неё главное изображение (с наименьшей позицией); остальные при откате теряются
в БД (объекты в S3 остаются).

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-23
"""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "injector_images",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("injector_id", sa.Integer(), nullable=False),
        sa.Column("image_key", sa.String(length=255), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("position >= 0", name=op.f("ck_injector_images_position_non_negative")),
        sa.ForeignKeyConstraint(
            ["injector_id"],
            ["injectors.id"],
            name=op.f("fk_injector_images_injector_id_injectors"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_injector_images")),
        sa.UniqueConstraint("image_key", name=op.f("uq_injector_images_image_key")),
    )
    op.create_index(
        "ix_injector_images_injector_position", "injector_images", ["injector_id", "position"]
    )
    op.execute(
        "INSERT INTO injector_images (injector_id, image_key, position) "
        "SELECT id, image_key, 0 FROM injectors WHERE image_key IS NOT NULL"
    )
    op.drop_column("injectors", "image_key")


def downgrade() -> None:
    op.add_column("injectors", sa.Column("image_key", sa.String(length=255), nullable=True))
    op.execute(
        "UPDATE injectors SET image_key = ("
        "SELECT image_key FROM injector_images "
        "WHERE injector_images.injector_id = injectors.id ORDER BY position, id LIMIT 1)"
    )
    op.drop_index("ix_injector_images_injector_position", table_name="injector_images")
    op.drop_table("injector_images")
