"""Вспомогательные функции модуля клиентов на ремонт."""

from app.core.phone import normalize_phone


def phone_fragment(digits: str) -> str:
    """Фрагмент телефона из поискового запроса: полный номер приводится к виду 7XXXXXXXXXX, часть номера остаётся как есть."""
    if len(digits) in (10, 11):
        return normalize_phone(digits) or digits
    return digits
