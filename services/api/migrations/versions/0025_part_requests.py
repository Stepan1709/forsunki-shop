"""Заявки на товар: тип заявки, количество, ссылка на товар и копии его полей.

Заявки на товар лежат в той же таблице repair_requests, что и заявки на ремонт: у них общие идемпотентность, защита
от ботов, письма и список в админке. У старых заявок тип `repair`.

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-09
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None

request_kind = postgresql.ENUM("repair", "part", name="request_kind", create_type=False)


def upgrade() -> None:
    postgresql.ENUM("repair", "part", name="request_kind").create(op.get_bind(), checkfirst=True)
    op.add_column(
        "repair_requests",
        sa.Column("kind", request_kind, server_default="repair", nullable=False),
    )
    op.add_column("repair_requests", sa.Column("quantity", sa.Integer(), nullable=True))
    op.add_column("repair_requests", sa.Column("injector_id", sa.Integer(), nullable=True))
    op.add_column(
        "repair_requests", sa.Column("part_article", sa.String(length=100), nullable=True)
    )
    op.add_column(
        "repair_requests", sa.Column("part_manufacturer", sa.String(length=100), nullable=True)
    )
    op.add_column("repair_requests", sa.Column("part_name", sa.String(length=200), nullable=True))
    op.alter_column(
        "repair_requests", "vehicle", existing_type=sa.String(length=200), nullable=True
    )
    op.alter_column("repair_requests", "description", existing_type=sa.Text(), nullable=True)
    op.create_foreign_key(
        op.f("fk_repair_requests_injector_id_injectors"),
        "repair_requests",
        "injectors",
        ["injector_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint(
        op.f("ck_repair_requests_kind_fields"),
        "repair_requests",
        "(kind = 'repair' AND vehicle IS NOT NULL AND description IS NOT NULL)"
        " OR (kind = 'part' AND quantity IS NOT NULL AND quantity > 0)",
    )
    op.create_index("ix_repair_requests_kind_created", "repair_requests", ["kind", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_repair_requests_kind_created", table_name="repair_requests")
    op.drop_constraint(op.f("ck_repair_requests_kind_fields"), "repair_requests", type_="check")
    op.drop_constraint(
        op.f("fk_repair_requests_injector_id_injectors"), "repair_requests", type_="foreignkey"
    )
    # Заявки на товар в старой схеме не имеют смысла (нет обязательных vehicle и description): удаляем.
    op.execute("DELETE FROM repair_requests WHERE kind = 'part'")
    op.alter_column("repair_requests", "description", existing_type=sa.Text(), nullable=False)
    op.alter_column(
        "repair_requests", "vehicle", existing_type=sa.String(length=200), nullable=False
    )
    for column in (
        "part_name",
        "part_manufacturer",
        "part_article",
        "injector_id",
        "quantity",
        "kind",
    ):
        op.drop_column("repair_requests", column)
    postgresql.ENUM(name="request_kind").drop(op.get_bind(), checkfirst=True)
