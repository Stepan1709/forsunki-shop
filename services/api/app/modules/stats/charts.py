"""Графики отчёта картинками PNG для Telegram.

Matplotlib импортируется внутри функции: библиотека тяжёлая, а нужна только воркеру несколько раз в месяц. Рисуем через
Figure без pyplot: pyplot хранит ссылки на графики и в долгоживущем процессе копил бы память.
"""

import os
from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO

from app.modules.stats.schemas import PeriodPoint
from app.modules.stats.telegram_report import (
    MONTHS,
    WEEKDAYS,
    Period,
    ReportKind,
    number,
)

# Два цвета, различимые и при дальтонизме; серии дополнительно подписаны в легенде.
_COLORS = ("#257de0", "#f47230")
_TEXT, _MUTED, _GRID = "#191919", "#666666", "#e4e4e4"


@dataclass(frozen=True)
class _Chart:
    title: str
    y_label: str
    series: list[tuple[str, Callable[[PeriodPoint], float]]]
    is_money: bool = False


_CHARTS = [
    _Chart("Просмотры страниц", "Просмотры", [("Страницы", lambda p: p.page_views)]),
    _Chart("Просмотры карточек товаров", "Просмотры", [("Карточки", lambda p: p.product_views)]),
    _Chart("Новые регистрации", "Регистрации", [("Регистрации", lambda p: p.registrations)]),
    _Chart(
        "Заявки",
        "Заявки",
        [
            ("На ремонт", lambda p: p.repair_requests),
            ("На товар", lambda p: p.part_requests),
        ],
    ),
    _Chart(
        "Заказы",
        "Заказы",
        [("Созданы", lambda p: p.orders_created), ("Оплачены", lambda p: p.orders)],
    ),
    _Chart(
        "Выручка по оплаченным заказам",
        "Рубли",
        [("Выручка", lambda p: p.revenue_kopecks / 100)],
        is_money=True,
    ),
]


def x_labels(period: Period, points: list[PeriodPoint]) -> list[str]:
    if period.kind is ReportKind.YEAR:
        return [MONTHS[p.start.month - 1][:3] for p in points]
    if period.kind is ReportKind.MONTH:
        return [str(p.start.day) for p in points]
    return [f"{WEEKDAYS[p.start.weekday()]}\n{p.start:%d.%m}" for p in points]


def render_charts(period: Period, points: list[PeriodPoint]) -> list[bytes]:
    """Картинки PNG, по одной на показатель. Работает секунды и занимает процессор: вызывать в отдельном потоке."""
    return [_render(chart, period, points) for chart in _CHARTS]


def _render(chart: _Chart, period: Period, points: list[PeriodPoint]) -> bytes:
    # Кэш шрифтов: в контейнере писать можно только в /tmp.
    os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib")  # noqa: S108
    from matplotlib.figure import Figure
    from matplotlib.ticker import FuncFormatter, MaxNLocator

    figure = Figure(figsize=(9, 5), dpi=130, facecolor="white", layout="constrained")
    axes = figure.subplots()
    positions = range(len(points))
    count = len(chart.series)
    width = 0.72 / count
    top = 0.0
    for index, (name, get) in enumerate(chart.series):
        values = [get(p) for p in points]
        top = max(top, *values)
        shift = (index - (count - 1) / 2) * width
        bars = axes.bar(
            [x + shift for x in positions],
            values,
            width=width * 0.92,
            color=_COLORS[index],
            label=name,
            zorder=2,
        )
        # Подписи у всех столбиков читаются, пока их мало; на графике месяца подписан только самый высокий.
        show_all = len(points) <= 12
        highest = values.index(max(values))
        labels = [
            _value(v, chart) if v and (show_all or i == highest) else ""
            for i, v in enumerate(values)
        ]
        axes.bar_label(bars, labels=labels, padding=2, fontsize=9, color=_TEXT)

    axes.set_title(
        f"{chart.title} за {period.title}",
        fontsize=14,
        color=_TEXT,
        loc="left",
        pad=28 if count > 1 else 12,
    )
    axes.set_xlabel(
        {ReportKind.YEAR: "Месяц", ReportKind.MONTH: "День месяца"}.get(period.kind, "День"),
        color=_MUTED,
    )
    axes.set_ylabel(chart.y_label, color=_MUTED)
    axes.set_xticks(list(positions), x_labels(period, points))
    axes.set_ylim(0, top * 1.12 if top else 1)  # всё по нулям: пустой график с осью от 0 до 1
    axes.yaxis.set_major_locator(MaxNLocator(nbins=6, integer=True))
    axes.yaxis.set_major_formatter(FuncFormatter(lambda v, _pos: number(round(v))))
    axes.tick_params(colors=_MUTED, length=0, labelsize=9)
    axes.grid(axis="y", color=_GRID, linewidth=0.8, zorder=0)
    for side in ("top", "right", "left"):
        axes.spines[side].set_visible(False)
    axes.spines["bottom"].set_color(_GRID)
    if count > 1:
        axes.legend(
            loc="lower left", bbox_to_anchor=(0, 1), ncols=count, frameon=False, labelcolor=_TEXT
        )
    buffer = BytesIO()
    figure.savefig(buffer, format="png")
    return buffer.getvalue()


def _value(value: float, chart: _Chart) -> str:
    return short_rubles(value) if chart.is_money else number(round(value))


def short_rubles(value: float) -> str:
    """Короткая сумма для подписи столбика: полные числа соседних столбиков налезали бы друг на друга."""
    if value >= 999_500:
        return f"{value / 1_000_000:.1f} млн".replace(".", ",")
    if value >= 1000:
        return f"{value / 1000:.0f} тыс."
    return number(round(value))
