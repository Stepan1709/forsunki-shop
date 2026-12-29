"""Яндекс Метрика: согласие посетителя, условия подключения счётчика и список целей.

Счётчик попадает на страницу, только если задан его номер, посетитель согласился и это не сотрудник. Решает сервер: без
согласия в странице нет ни одного обращения к Яндексу, а не «скрипт загружен, но молчит».
"""

import enum
from dataclasses import dataclass
from typing import Literal

from fastapi import Request, Response

from app.config import Settings
from app.legal import ANALYTICS_VERSION
from app.user_agent import is_bot

COOKIE = "analytics"
COOKIE_MAX_AGE = 60 * 60 * 24 * 365
# Страницы с данными посетителя: Вебвизор вместо их содержимого запишет размытый случайный текст.
_PRIVATE_PATHS = (
    "/profile",
    "/orders",
    "/login",
    "/register",
    "/verify-email",
    "/forgot-password",
    "/reset-password",
)
# Страницы о данных: их можно прочитать до ответа.
_ABOUT_DATA = ("/cookies", "/privacy", "/consent")


class Goal(enum.StrEnum):
    """Цели счётчика. Эти же имена вводятся в настройках Метрики (JavaScript-событие), поэтому их нельзя менять."""

    REPAIR_START = "repair_start"  # начал заполнять заявку на ремонт
    REPAIR_SENT = "repair_sent"
    PART_START = "part_start"  # начал заполнять заявку на товар
    PART_SENT = "part_sent"
    FORM_ERROR = "form_error"  # заявка не принята: ошибка в полях
    SEARCH_EMPTY = "search_empty"  # магазин ничего не нашёл
    CART_ADD = "cart_add"
    ORDER_CREATED = "order_created"
    REGISTERED = "registered"
    PHONE_CLICK = "phone_click"
    EMAIL_CLICK = "email_click"


Choice = Literal["yes", "no"]


@dataclass(frozen=True)
class Metrika:
    """Что показать на странице."""

    available: bool  # счётчик настроен на этом сервере
    counter_id: int | None  # номер, если счётчик нужно подключить
    ask: bool  # показать вопрос о согласии
    choice: Choice | None
    private: bool  # содержимое страницы нельзя записывать


def read_choice(request: Request) -> Choice | None:
    """Прежний ответ посетителя. Ответ на старую редакцию текста не считается: спросим снова."""
    version, _, answer = request.cookies.get(COOKIE, "").partition(":")
    if version != ANALYTICS_VERSION:
        return None
    return "yes" if answer == "yes" else "no" if answer == "no" else None


def metrika_for(request: Request, settings: Settings, *, is_staff: bool) -> Metrika:
    path = request.url.path
    # Сотрудники видят данные клиентов, а их визиты исказили бы статистику.
    enabled = settings.yandex_metrika_id is not None and not is_staff
    enabled = enabled and not path.startswith("/admin")
    choice = read_choice(request)
    # Сайт открыт внутри страницы Метрики: владелец смотрит карту кликов. Другим сайтам это запрещает nginx
    # (frame-ancestors). Cookie во фрейм браузер не передаёт, поэтому согласие там не узнать и не сохранить, а карту
    # рисует сам счётчик. Просмотры при этом не отправляются (см. metrika.js).
    framed = request.headers.get("sec-fetch-dest") == "iframe"
    return Metrika(
        available=settings.yandex_metrika_id is not None,
        counter_id=settings.yandex_metrika_id if enabled and (framed or choice == "yes") else None,
        # Окно закрывает страницу, поэтому его нет там, где объясняется, на что соглашаются, и у роботов.
        ask=enabled
        and not framed
        and choice is None
        and path not in _ABOUT_DATA
        and not is_bot(request.headers.get("user-agent")),
        choice=choice,
        private=path.startswith(_PRIVATE_PATHS),
    )


def save_choice(request: Request, response: Response, choice: Choice, settings: Settings) -> None:
    response.set_cookie(
        COOKIE,
        f"{ANALYTICS_VERSION}:{choice}",
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )
    if choice == "no":
        # Отозвал согласие: убираем и cookie, которые Метрика успела поставить на наш домен.
        for name in request.cookies:
            if name.startswith("_ym_"):
                response.delete_cookie(name)
                response.delete_cookie(name, domain=f".{request.url.hostname}")
