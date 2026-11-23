"""Клиенты на ремонт и история ремонтов.

Таблицы repair_clients (клиент по телефону или почте) и repair_jobs (один ремонт). Таблица заявок repair_requests
не меняется. Статусы и причины отмены это enum-типы PostgreSQL.

Revision ID: 0018
Revises: 0017
Create Date: 2026-11-27
"""

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "repair_clients",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("phone", sa.String(length=32), nullable=True),
        sa.Column("phone_normalized", sa.String(length=16), nullable=True),
        sa.Column("email", sa.String(length=254), nullable=True),
        sa.Column(
            "source",
            sa.Enum("site_request", "manual", name="repair_client_source"),
            nullable=False,
        ),
        sa.Column("source_note", sa.String(length=100), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "phone_normalized IS NOT NULL OR email IS NOT NULL",
            name=op.f("ck_repair_clients_has_contact"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_repair_clients_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_repair_clients_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_repair_clients")),
    )
    op.create_index(
        "uq_repair_clients_phone_normalized",
        "repair_clients",
        ["phone_normalized"],
        unique=True,
        postgresql_where=sa.text("phone_normalized IS NOT NULL"),
    )
    op.create_index("ix_repair_clients_email_lower", "repair_clients", [sa.text("lower(email)")])

    op.create_table(
        "repair_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("repair_request_id", sa.Uuid(), nullable=True),
        sa.Column(
            "status",
            sa.Enum("IN_PROGRESS", "DONE", "CANCELLED", name="repair_job_status"),
            nullable=False,
        ),
        sa.Column("vehicle", sa.String(length=200), nullable=False),
        sa.Column("injector", sa.String(length=200), nullable=True),
        sa.Column("problem", sa.Text(), nullable=False),
        sa.Column("works_description", sa.Text(), nullable=True),
        sa.Column("price_kopecks", sa.Integer(), nullable=True),
        sa.Column(
            "cancel_reason",
            sa.Enum("client_declined", "not_repairable", "other", name="repair_cancel_reason"),
            nullable=True,
        ),
        sa.Column("cancel_comment", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "price_kopecks IS NULL OR price_kopecks >= 0",
            name=op.f("ck_repair_jobs_price_non_negative"),
        ),
        sa.CheckConstraint(
            "(status = 'CANCELLED') = (cancel_reason IS NOT NULL)",
            name=op.f("ck_repair_jobs_cancel_reason_iff_cancelled"),
        ),
        sa.ForeignKeyConstraint(
            ["client_id"],
            ["repair_clients.id"],
            name=op.f("fk_repair_jobs_client_id_repair_clients"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_repair_jobs_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["repair_request_id"],
            ["repair_requests.id"],
            name=op.f("fk_repair_jobs_repair_request_id_repair_requests"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_repair_jobs")),
        sa.UniqueConstraint("repair_request_id", name=op.f("uq_repair_jobs_repair_request_id")),
    )
    op.create_index(
        "ix_repair_jobs_client_created", "repair_jobs", ["client_id", sa.text("created_at DESC")]
    )


def downgrade() -> None:
    op.drop_index("ix_repair_jobs_client_created", table_name="repair_jobs")
    op.drop_table("repair_jobs")
    op.drop_index("ix_repair_clients_email_lower", table_name="repair_clients")
    op.drop_index("uq_repair_clients_phone_normalized", table_name="repair_clients")
    op.drop_table("repair_clients")
    op.execute("DROP TYPE repair_cancel_reason")
    op.execute("DROP TYPE repair_job_status")
    op.execute("DROP TYPE repair_client_source")
