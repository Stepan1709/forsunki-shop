"""Jinja2: окружение, фильтры и общий контекст страниц."""

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app.assets import brand_logo, static_url
from app.config import Settings
from app.deps import CurrentUser, current_user
from app.markup import Crumb, breadcrumbs, business, graph
from app.metrika import metrika_for
from app.product_url import product_url
from app.seo import seo_for
from app.sessions import Session, mask_token
from app.shop_profile import shop_of

BASE = Path(__file__).parent
templates = Jinja2Templates(directory=BASE / "templates")

_MSK = ZoneInfo("Europe/Moscow")
NBSP = " "

STATUS_LABELS = {
    "PENDING_PAYMENT": ("Ожидает оплаты", "amber"),
    "PAID": ("Оплачен", "green"),
    "PAYMENT_FAILED": ("Платёж отклонён", "red"),
    "CANCELLED": ("Отменён", "gray"),
    "EXPIRED": ("Не оплачен вовремя", "gray"),
}
PAYMENT_METHOD_LABELS = {
    "online": "Картой онлайн",
    "cash": "При получении (наличными или переводом)",
}
CONDITION_LABELS = {"new": "Новая", "remanufactured": "Восстановленная"}

# Виды деталей базы знаний по технике: название одной детали и заголовок раздела.
PART_KINDS = {
    "injector": ("Форсунка", "Форсунки"),
    "high_pressure_pump": ("ТНВД", "ТНВД"),
    "unit_pump": ("Секция насоса", "Секции насоса"),
    "nozzle": ("Распылитель", "Распылители"),
    "control_valve": ("Клапан", "Клапаны"),
    "other": ("Деталь", "Другие детали"),
}


def money(kopecks: int) -> str:
    rubles, kop = divmod(int(kopecks), 100)
    return f"{rubles:,}".replace(",", NBSP) + f",{kop:02d}{NBSP}₽"


def dt(value: str | datetime) -> str:
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    return parsed.astimezone(_MSK).strftime("%d.%m.%Y %H:%M")


def rubles_input(kopecks: int) -> str:
    """Цена для поля формы: 4500000 -> '45000.00'."""
    return f"{Decimal(int(kopecks)) / 100:.2f}"


def parse_rubles(text: str) -> int | None:
    """'45 000,50' -> 4500050. Деньги считаем Decimal, а не float; неверный ввод даёт None."""
    cleaned = text.replace(NBSP, "").replace(" ", "").replace(",", ".")
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    if value < 0 or value != value.quantize(Decimal("0.01")):
        return None
    return int(value * 100)


def paragraphs(text: str) -> list[str]:
    """Текст -> абзацы: пустая строка между абзацами делит их. Пустые абзацы отбрасываются."""
    return [p.strip() for p in str(text).replace("\r\n", "\n").split("\n\n") if p.strip()]


# Размер одной картинки товара (совпадает с настройкой api; настоящая проверка там и в маршруте загрузки).
MAX_IMAGE_BYTES = 2 * 1024 * 1024

# Разделы в шапке: адрес и подпись. Страница относится к разделу, если её адрес совпадает с ним или вложен в него.
MAIN_TABS: tuple[tuple[str, str], ...] = (
    ("/shop", "Магазин"),
    ("/repair", "Ремонт"),
    ("/about", "О нас"),
)


def current_tab(path: str) -> str:
    """Адрес раздела шапки, к которому относится страница (`/shop/12` -> `/shop`), или пустая строка."""
    for href, _text in MAIN_TABS:
        if path == href or path.startswith(href + "/"):
            return href
    return ""


def tel(phone: str) -> str:
    """Номер для ссылки tel: только цифры и плюс."""
    return re.sub(r"[^\d+]", "", phone)


templates.env.filters["money"] = money
templates.env.filters["paragraphs"] = paragraphs
templates.env.filters["dt"] = dt
templates.env.filters["tel"] = tel
templates.env.globals.update(
    status_labels=STATUS_LABELS,
    payment_method_labels=PAYMENT_METHOD_LABELS,
    condition_labels=CONDITION_LABELS,
    part_kinds=PART_KINDS,
    rubles_input=rubles_input,
    main_tabs=MAIN_TABS,
    static=static_url,
    brand_logo=brand_logo,
    product_url=product_url,
    max_image_bytes=MAX_IMAGE_BYTES,  # лимит одной картинки: нужен скрипту загрузки (data-max-bytes)
)


# Картинки превью ссылки в мессенджерах и соцсетях (см. scripts/make_og_images.py). Большое окно: баннер 1,91:1,
# маленькое: квадрат. Выбор по адресу страницы: `?preview=small`; для мессенджера это другая ссылка со своим кешем превью.
OG_WIDE = ("/static/brand/og-image.png", 1200, 630)
OG_SQUARE = ("/static/brand/og-image-square.png", 600, 600)


def open_graph(request: Request, settings: Settings, context: dict[str, Any]) -> dict[str, Any]:
    """Мета-теги превью ссылки. Страница может переопределить `og_title`, `og_description`, `og_image`, `og_type`
    (например, карточка товара подставляет фото товара); остальное берётся из шаблона и логотипа."""
    site = settings.site_url.rstrip("/")
    small = request.query_params.get("preview") == "small"
    url = site + request.url.path + ("?preview=small" if small else "")
    custom_image = context.get("og_image")
    if custom_image:
        image, width, height = str(custom_image), None, None  # размеры чужой картинки неизвестны
    else:
        path, width, height = OG_SQUARE if small else OG_WIDE
        image = site + path
    return {
        "type": context.get("og_type", "website"),
        "title": context.get("og_title"),  # пусто: берётся заголовок страницы из шаблона
        "description": context.get("og_description"),
        "url": url,
        "image": image,
        "width": width,
        "height": height,
        "twitter_card": "summary_large_image" if (width == 1200) else "summary",
    }


def render(
    request: Request, name: str, context: dict[str, Any] | None = None, status_code: int = 200
) -> HTMLResponse:
    """Страница с общим контекстом: пользователь, CSRF-токен, всплывающие сообщения, настройки магазина."""
    session: Session = request.state.session
    settings: Settings = request.app.state.settings
    user: CurrentUser | None = current_user(session)
    full: dict[str, Any] = {
        "request": request,
        "user": user,
        # Маскируется заново на каждой странице: ответы сжимаются, и неизменный токен можно было бы угадать по размеру (BREACH).
        "csrf_token": mask_token(session.csrf_token),
        "flash": session.pop_flash(),
        "goals": session.pop_goals(),
        "metrika": metrika_for(request, settings, is_staff=user is not None and user.is_staff),
        "shop": shop_of(request),  # название, контакты, реквизиты (правятся в админке)
        "app_settings": settings,  # настройки процесса (например, лимит изображений)
        "current_tab": current_tab(request.url.path),  # какой раздел шапки подсветить
        **(context or {}),
    }
    full["og"] = open_graph(request, settings, full)
    crumbs: list[Crumb] = full.get("crumbs", [])
    nodes = [*full.get("schema", []), *([breadcrumbs(crumbs, settings)] if crumbs else [])]
    # На каждой странице с разметкой есть и сама мастерская: на неё ссылаются услуги и товары.
    full["schema_graph"] = graph([business(full["shop"], settings), *nodes]) if nodes else None
    full["seo"] = seo_for(
        request, settings, status=status_code, shop_classes=full.get("shop_classes")
    )
    return templates.TemplateResponse(request, name, full, status_code=status_code)
