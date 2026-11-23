"""Вспомогательные функции модуля клиентов на ремонт."""

import re

_NON_DIGIT = re.compile(r"\D")


def normalize_phone(raw: str | None) -> str | None:
    """Телефон для сравнения: только цифры, российский номер приводится к виду 7XXXXXXXXXX.

    '8 916 123-45-67', '+7 (916) 123-45-67' и '9161234567' дают одно значение '79161234567': по нему клиента находят,
    как бы он ни записал номер, и по нему стоит уникальность. Остальные номера остаются просто цифрами (иностранные,
    короткие); пустой результат это None.

    Работает по образцу `normalize_oem` из каталога.
    """
    if raw is None:
        return None
    digits = _NON_DIGIT.sub("", raw)
    if not digits:
        return None
    if len(digits) == 11 and digits.startswith("8"):
        return "7" + digits[1:]
    if len(digits) == 10:
        return "7" + digits
    return digits


def phone_fragment(digits: str) -> str:
    """Фрагмент телефона из поискового запроса: полный номер приводится к виду 7XXXXXXXXXX, часть номера остаётся как есть."""
    if len(digits) in (10, 11):
        return normalize_phone(digits) or digits
    return digits
