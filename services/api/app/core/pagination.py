"""Постраничный вывод от новых к старым по паре (время создания, id).

Курсор указывает на последнюю показанную строку, поэтому стоимость страницы не растёт с её номером, а новые строки между
запросами не дают дублей и пропусков. Чтобы узнать, есть ли следующая страница, запрашивают на одну строку больше.
"""

import base64
import binascii
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Protocol

from app.core.errors import AppError

Cursor = tuple[datetime, uuid.UUID]


class _Row(Protocol):
    @property
    def id(self) -> uuid.UUID: ...
    @property
    def created_at(self) -> datetime: ...


def encode_cursor(created_at: datetime, row_id: uuid.UUID) -> str:
    return base64.urlsafe_b64encode(f"{created_at.isoformat()}|{row_id}".encode()).decode()


def decode_cursor(cursor: str) -> Cursor:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        created, row_id = raw.split("|")
        return datetime.fromisoformat(created), uuid.UUID(row_id)
    except (ValueError, binascii.Error):
        raise AppError("Некорректный курсор", status_code=422) from None


def parse_cursor(cursor: str | None) -> Cursor | None:
    return decode_cursor(cursor) if cursor else None


def split_page[T](
    rows: list[T], limit: int, entity: Callable[[T], _Row]
) -> tuple[list[T], str | None]:
    """Делит `limit + 1` строк на страницу и курсор следующей. `entity` достаёт из строки запись с временем и id."""
    page = rows[:limit]
    if len(rows) <= limit:
        return page, None
    last = entity(page[-1])
    return page, encode_cursor(last.created_at, last.id)
