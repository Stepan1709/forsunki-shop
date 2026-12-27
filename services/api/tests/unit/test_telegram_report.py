"""Отчёты в Telegram: периоды, текст, картинки и то, что токен бота не попадает в логи."""

import logging
from datetime import date, datetime

import httpx
import pytest

from app.core.telegram import TelegramClient, TelegramError
from app.modules.stats.charts import render_charts, short_rubles, x_labels
from app.modules.stats.schemas import PeriodPoint, StatsReport, TopViewed, Totals
from app.modules.stats.telegram_report import (
    ReportKind,
    due_day,
    money,
    period_of,
    periods_ending,
    report_text,
)

TOKEN = "123456:SECRET-TOKEN"


def make_report(day: date, *, value: int = 0, top: list[TopViewed] | None = None) -> StatsReport:
    numbers = dict.fromkeys(Totals.model_fields, value)
    return StatsReport(
        date_from=day,
        date_to=day,
        group="day",
        views_tracked_since=None,
        totals=Totals(**numbers),
        points=[PeriodPoint(start=day, **numbers)],
        top_viewed=top or [],
        top_purchased=[],
    )


@pytest.mark.parametrize(
    ("day", "kinds"),
    [
        (date(2026, 12, 26), ["day"]),
        (date(2026, 12, 27), ["day", "week"]),  # воскресенье
        (date(2026, 11, 30), ["day", "month"]),
        (date(2027, 2, 28), ["day", "week", "month"]),
        (date(2028, 2, 28), ["day"]),  # високосный год: месяц кончается 29-го
        (date(2028, 2, 29), ["day", "month"]),
        (date(2026, 12, 31), ["day", "month", "year"]),
    ],
)
def test_reports_for_a_day(day: date, kinds: list[str]) -> None:
    assert [p.kind.value for p in periods_ending(day)] == kinds


def test_periods_and_previous_ones() -> None:
    week = period_of(ReportKind.WEEK, date(2026, 12, 27))
    assert (week.start, week.end) == (date(2026, 12, 21), date(2026, 12, 27))
    previous = week.previous()
    assert previous is not None
    assert (previous.start, previous.end) == (date(2026, 12, 14), date(2026, 12, 20))
    february = period_of(ReportKind.MONTH, date(2027, 3, 31)).previous()
    assert february is not None
    assert february.end == date(2027, 2, 28)
    assert period_of(ReportKind.YEAR, date(2026, 5, 1)).previous() is None


def test_report_is_due_at_2359_and_not_lost_after_midnight() -> None:
    assert due_day(datetime(2026, 12, 27, 23, 58)) == date(2026, 12, 26)
    assert due_day(datetime(2026, 12, 27, 23, 59)) == date(2026, 12, 27)
    assert due_day(datetime(2026, 12, 28, 0, 5)) == date(2026, 12, 27)


def test_text_shows_zeros_comparison_and_tags() -> None:
    day = date(2026, 12, 27)
    text = report_text(
        period_of(ReportKind.DAY, day),
        make_report(day),
        make_report(day, value=1500),
        "https://shop.example",
    )
    assert "Статистика за 27.12.2026, вс" in text
    assert "#статистика #день" in text
    assert "Заявки на ремонт: <b>0</b> (накануне 1 500)" in text
    assert "Выручка: <b>0 ₽</b> (накануне 15 ₽)" in text
    assert "Карточки не открывали" in text


def test_text_escapes_titles_and_year_has_no_comparison() -> None:
    day = date(2026, 12, 31)
    top = [TopViewed(injector_id=1, oem_number="<1>", title="A & <b>", views=1234)]
    text = report_text(period_of(ReportKind.YEAR, day), make_report(day, top=top), None, "x")
    assert "1. A &amp; &lt;b&gt; (&lt;1&gt;): 1 234" in text
    assert "Статистика за 2026 год" in text
    assert "(прошл" not in text


def test_longest_text_fits_telegram_limit() -> None:
    day = date(2026, 12, 27)
    top = [
        TopViewed(injector_id=i, oem_number="9" * 64, title="&" * 200, views=9) for i in range(5)
    ]
    report = make_report(day, value=10**9, top=top)
    text = report_text(period_of(ReportKind.WEEK, day), report, report, "https://shop.example")
    assert len(text.replace("&amp;", "&")) < 4096  # лимит считается после разбора разметки


def test_money() -> None:
    assert money(9_080_000) == "90 800 ₽"
    assert money(150_050) == "1 500,50 ₽"
    assert [short_rubles(v) for v in (500, 90_800, 999_999, 2_724_000)] == [
        "500",
        "91 тыс.",
        "1,0 млн",
        "2,7 млн",
    ]


@pytest.mark.parametrize("value", [0, 7])
def test_charts_are_png_even_without_events(value: int) -> None:
    day = date(2026, 12, 27)
    charts = render_charts(period_of(ReportKind.WEEK, day), make_report(day, value=value).points)
    assert len(charts) == 6
    assert all(c.startswith(b"\x89PNG") for c in charts)


def test_axis_labels() -> None:
    points = make_report(date(2026, 12, 27)).points
    day = points[0].start
    assert x_labels(period_of(ReportKind.WEEK, day), points) == ["вс\n27.12"]
    assert x_labels(period_of(ReportKind.MONTH, day), points) == ["27"]
    assert x_labels(period_of(ReportKind.YEAR, day), points) == ["дек"]


@pytest.mark.parametrize("failure", ["status", "network"])
async def test_token_never_reaches_logs_or_errors(
    failure: str, caplog: pytest.LogCaptureFixture
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if failure == "network":
            raise httpx.ConnectTimeout("timeout", request=request)
        return httpx.Response(400, json={"ok": False, "description": "chat not found"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = TelegramClient(http, "https://api.telegram.org", TOKEN, "42")
        with caplog.at_level(logging.INFO), pytest.raises(TelegramError) as error:
            await client.send_message("привет")
    assert TOKEN not in str(error.value)
    assert error.value.__cause__ is None
    assert TOKEN not in caplog.text
