"""Магазин живёт по московскому времени: по нему считаются дни статистики и показываются даты."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

MSK = ZoneInfo("Europe/Moscow")


def today() -> date:
    return datetime.now(MSK).date()
