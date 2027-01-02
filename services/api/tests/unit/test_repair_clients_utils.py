"""Нормализация телефона и разбор поискового запроса клиентов на ремонт."""

import pytest

from app.core.phone import normalize_phone
from app.modules.repair_clients.repository import Query, parse_query
from app.modules.repair_clients.utils import phone_fragment


@pytest.mark.parametrize(
    "raw",
    ["8 916 123-45-67", "+7 (916) 123-45-67", "9161234567", "7-916-123-45-67", "89161234567"],
)
def test_russian_numbers_in_any_writing_give_one_value(raw: str) -> None:
    assert normalize_phone(raw) == "79161234567"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("+375 29 123-45-67", "375291234567"),  # иностранный номер остаётся цифрами
        ("12345", "12345"),
        ("  ", None),
        ("абв", None),
        ("", None),
        (None, None),
    ],
)
def test_other_numbers_stay_digits_and_empty_is_none(raw: str | None, expected: str | None) -> None:
    assert normalize_phone(raw) == expected


def test_phone_fragment_normalizes_full_numbers_only() -> None:
    assert phone_fragment("89161234567") == "79161234567"
    assert phone_fragment("9161234567") == "79161234567"
    assert phone_fragment("916123") == "916123"  # часть номера: как есть


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ivan@example.com", Query("email", "ivan@example.com")),
        ("  IVAN@Example.COM ", Query("email", "ivan@example.com")),
        ("@exam", Query("email", "@exam")),
        ("916-123", Query("phone", "916123")),
        ("+7 (916) 123", Query("phone", "7916123")),
        ("8 916 123-45-67", Query("phone", "79161234567")),
        ("Иван", Query("name", "Иван")),
        ("Иван 123", Query("name", "Иван 123")),  # есть буквы: имя, а не телефон
        ("12", None),  # короче трёх символов
        ("  ab ", None),
    ],
)
def test_query_kind_is_email_phone_or_name(text: str, expected: Query | None) -> None:
    assert parse_query(text) == expected
