"""Данные сайта и услуги ремонта в БД.

site_texts: название, контакты и реквизиты сайта (правятся в «Расширение → Настройки сайта»). Строк нет: действуют
значения по умолчанию из кода, равные прежним настройкам сайта.
repair_services: таблица цен со страницы «Ремонт», раньше она была зашита в код сайта; переносим те же 8 строк.

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-12
"""

import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None

SERVICES = [
    ("Диагностика форсунок на стенде", "от 1 500 ₽"),
    ("Диагностика ТНВД на стенде", "от 2 000 ₽"),
    ("Ремонт ТНВД (топливный насос высокого давления)", "от 8 000 ₽"),
    ("Чистка и проверка (ультразвук)", "от 2 500 ₽"),
    ("Ремонт Common Rail (Bosch, Denso, Delphi, Siemens)", "от 6 000 ₽"),
    ("Ремонт насос-форсунки", "от 5 500 ₽"),
    ("Замена распылителя и клапана", "от 3 500 ₽"),
    ("Кодирование и адаптация (IMA/C2I)", "от 1 000 ₽"),
]


def upgrade() -> None:
    op.create_table(
        "site_texts",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_site_texts_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_site_texts")),
    )
    services = op.create_table(
        "repair_services",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("price", sa.String(length=100), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_repair_services")),
    )
    op.bulk_insert(
        services,
        [{"title": t, "price": p, "position": n} for n, (t, p) in enumerate(SERVICES, 1)],
    )


def downgrade() -> None:
    op.drop_table("repair_services")
    op.drop_table("site_texts")
