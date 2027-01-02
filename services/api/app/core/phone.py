"""Телефон: одна проверка и одно приведение для заявок, клиентов и аккаунтов."""

import re

_ALLOWED = re.compile(r"[0-9+()\- ]{6,32}")
_NON_DIGIT = re.compile(r"\D")


def check_phone(value: str | None) -> str | None:
    """Проверка для схем Pydantic. Цифр не больше 15: столько бывает в международном номере."""
    if value is None:
        return None
    if not _ALLOWED.fullmatch(value) or not 5 <= len(_NON_DIGIT.sub("", value)) <= 15:
        raise ValueError("Телефон: цифры, пробелы, +, -, скобки; от 6 символов")
    return value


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
