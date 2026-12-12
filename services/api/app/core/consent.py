"""Согласие на обработку персональных данных (152-ФЗ).

Форма с контактами (регистрация, заявка на ремонт, заявка на товар) принимается только с явным согласием. В БД
записываются дата согласия и версия текста: если текст согласия изменится, по версии видно, на какую редакцию его дали.
Версия совпадает с редакцией страниц «Политика» и «Согласие» на сайте (web/app/legal.py): меняя тексты, меняйте обе.
"""

from datetime import UTC, datetime

CONSENT_VERSION = "2026-12-12"
CONSENT_REQUIRED = "Нужно согласие на обработку персональных данных"


def require_consent(value: bool) -> bool:
    """Валидатор поля `consent`: без явного true форма не принимается."""
    if value is not True:
        raise ValueError(CONSENT_REQUIRED)
    return value


def consent_now() -> tuple[datetime, str]:
    """Когда и на какую редакцию текста дано согласие (для записи в БД)."""
    return datetime.now(UTC), CONSENT_VERSION
