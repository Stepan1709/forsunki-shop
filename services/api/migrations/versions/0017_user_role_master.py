"""Роль master (мастер ремонта).

В enum user_role добавляется значение master. ALTER TYPE ... ADD VALUE нельзя выполнять внутри транзакции вместе
с использованием нового значения, поэтому команда идёт в autocommit_block, а в самой миграции значение не используется.

Откат значение из enum не удаляет (PostgreSQL этого не умеет): пользователи с ролью master после отката схемы
остались бы с неизвестной ролью, поэтому откат ничего не делает, а полный откат до 0001 удаляет тип целиком (0002).
IF NOT EXISTS нужен, чтобы повторный накат после отката (когда тип пересоздан миграцией 0002) тоже проходил.

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-26
"""

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE user_role ADD VALUE IF NOT EXISTS 'master'")


def downgrade() -> None:
    # Значение enum удалить нельзя: см. описание выше.
    pass
