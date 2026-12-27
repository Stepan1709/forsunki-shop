"""Отчёты со статистикой для Telegram: за какие периоды они бывают и как выглядит текст. Чистая логика без БД и сети."""

import enum
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from html import escape

from app.modules.stats.schemas import Group, StatsReport, Totals

# Отчёт уходит в 23:59 по Москве, чтобы день в чате совпадал с днём отчёта.
SEND_AT = time(23, 59)
TOP = 5

MONTHS = [
    "январь", "февраль", "март", "апрель", "май", "июнь",
    "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь",
]  # fmt: skip
WEEKDAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]


class ReportKind(enum.StrEnum):
    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    YEAR = "year"


# Метки для поиска в чате: по #статистика видны только отчёты, по #сбой только неполадки (deploy/alertmanager).
_TAGS = {
    ReportKind.DAY: "#статистика #день",
    ReportKind.WEEK: "#статистика #неделя",
    ReportKind.MONTH: "#статистика #месяц",
    ReportKind.YEAR: "#статистика #год",
}
_PREVIOUS = {
    ReportKind.DAY: "накануне",
    ReportKind.WEEK: "прошлая неделя",
    ReportKind.MONTH: "прошлый месяц",
}


@dataclass(frozen=True)
class Period:
    kind: ReportKind
    start: date
    end: date

    @property
    def group(self) -> Group:
        return "month" if self.kind is ReportKind.YEAR else "day"

    @property
    def title(self) -> str:
        if self.kind is ReportKind.DAY:
            return f"{self.end:%d.%m.%Y}, {WEEKDAYS[self.end.weekday()]}"
        if self.kind is ReportKind.WEEK:
            return f"неделю {self.start:%d.%m}–{self.end:%d.%m.%Y}"
        if self.kind is ReportKind.MONTH:
            return f"{MONTHS[self.end.month - 1]} {self.end.year}"
        return f"{self.end.year} год"

    @property
    def tags(self) -> str:
        return _TAGS[self.kind]

    def previous(self) -> "Period | None":
        """Период для сравнения. У года его нет: просмотры хранятся год, и сравнение было бы неверным."""
        if self.kind is ReportKind.YEAR:
            return None
        return period_of(self.kind, self.start - timedelta(days=1))


def period_of(kind: ReportKind, day: date) -> Period:
    """Период, в который попадает день."""
    if kind is ReportKind.DAY:
        return Period(kind, day, day)
    if kind is ReportKind.WEEK:
        start = day - timedelta(days=day.weekday())
        return Period(kind, start, start + timedelta(days=6))
    if kind is ReportKind.MONTH:
        next_month = (day.replace(day=28) + timedelta(days=4)).replace(day=1)
        return Period(kind, day.replace(day=1), next_month - timedelta(days=1))
    return Period(kind, date(day.year, 1, 1), date(day.year, 12, 31))


def due_day(now: datetime) -> date:
    """Последний день, за который уже пора отправить отчёты. `now` по московскому времени.

    До 23:59 это вчера: если вечером воркер или связь не работали, отчёт уйдёт позже, но в пределах суток.
    """
    return now.date() if now.time() >= SEND_AT else now.date() - timedelta(days=1)


def periods_ending(day: date) -> list[Period]:
    """Отчёты за этот день: ежедневный всегда, остальные, если день закрывает неделю, месяц или год."""
    return [p for kind in ReportKind if (p := period_of(kind, day)).end == day]


def number(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def money(kopecks: int) -> str:
    rubles, rest = divmod(kopecks, 100)
    return f"{number(rubles)},{rest:02d} ₽" if rest else f"{number(rubles)} ₽"


_ROWS: list[tuple[str, Callable[[Totals], int], Callable[[int], str]]] = [
    ("Просмотры страниц", lambda t: t.page_views, number),
    ("Просмотры карточек", lambda t: t.product_views, number),
    ("Регистрации", lambda t: t.registrations, number),
    ("Заявки на ремонт", lambda t: t.repair_requests, number),
    ("Заявки на товар", lambda t: t.part_requests, number),
    ("Заказы созданы", lambda t: t.orders_created, number),
    ("Заказы оплачены", lambda t: t.orders, number),
    ("Выручка", lambda t: t.revenue_kopecks, money),
]


def report_text(
    period: Period, report: StatsReport, previous: StatsReport | None, site_url: str
) -> str:
    """Сводка в HTML для Telegram. Нули показываем тоже: так видно, что отчёт пришёл, а событий не было."""
    lines = [f"📊 <b>Статистика за {period.title}</b>", period.tags, ""]
    for label, get, show in _ROWS:
        line = f"{label}: <b>{show(get(report.totals))}</b>"
        if previous is not None:
            line += f" ({_PREVIOUS[period.kind]} {show(get(previous.totals))})"
        lines.append(line)
    lines += ["", f"<b>Топ-{TOP} карточек по просмотрам</b>"]
    if report.top_viewed:
        lines += [
            f"{place}. {escape(item.title)} ({escape(item.oem_number)}): {number(item.views)}"
            for place, item in enumerate(report.top_viewed[:TOP], start=1)
        ]
    else:
        lines.append("Карточки не открывали")
    return "\n".join([*lines, "", escape(site_url)])
