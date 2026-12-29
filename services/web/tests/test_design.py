"""Стиль сайта: тёмная графитовая сцена, резкие углы, заглавные буквы у кнопок и меню, полноширинные блоки на главной."""

import re
from pathlib import Path

import httpx
import pytest

from tests.fake_api import INJECTORS, FakeApi

WEB = Path(__file__).resolve().parents[1]
ROOT = WEB.parents[1]
CONFIG = (WEB / "tailwind.config.js").read_text(encoding="utf-8")
INPUT_CSS = (WEB / "app" / "static" / "input.css").read_text(encoding="utf-8")
TEMPLATES = list((WEB / "app" / "templates").glob("**/*.html"))


def component(name: str) -> str:
    match = re.search(rf"\.{name} \{{ @apply ([^;]+);", INPUT_CSS)
    assert match, f"в input.css нет компонента .{name}"
    return match.group(1)


# ------------------------------------------------------------------------------------ тёмная сцена
async def test_site_is_dark_everywhere(client: httpx.AsyncClient) -> None:
    for path in ("/", "/shop", "/login", "/about"):
        page = (await client.get(path)).text
        assert '<html lang="ru" class="dark">' in page, path
        body = re.search(r"<body class=\"([^\"]*)\"", page)
        assert body, path
        assert "bg-slate-900" in body.group(1), path  # фон страницы тёмный графит


def test_tailwind_uses_class_based_dark_mode() -> None:
    assert re.search(r'darkMode:\s*"class"', CONFIG)


def test_header_and_footer_are_darker_than_the_page() -> None:
    base = (WEB / "app" / "templates" / "base.html").read_text(encoding="utf-8")
    assert re.search(r"<header[^>]* class=\"[^\"]*bg-slate-950", base)
    assert re.search(r"<footer[^>]* class=\"[^\"]*bg-slate-950", base)


# ------------------------------------------------------------------------------------ резкие углы
def test_radius_is_zero_except_inputs_and_badges() -> None:
    radius = re.search(r"borderRadius:\s*\{(.*?)\},\s*extend", CONFIG, re.S)
    assert radius, "в конфигурации нет borderRadius"
    values = dict(re.findall(r"\"?([\w]+)\"?:\s*\"([^\"]+)\"", radius.group(1)))
    for name in ("DEFAULT", "md", "lg", "xl", "2xl", "3xl"):
        assert values[name] == "0px", name  # кнопки, карточки и плашки с резкими углами
    assert values["input"] == "4px"
    assert values["full"] == "9999px"  # бейджи остаются «таблетками»


def test_components_follow_the_style() -> None:
    assert "uppercase" in component("btn")
    assert "tracking-" in component("btn")
    assert "font-bold" in component("btn")
    assert "rounded" not in component("btn")
    card = component("card")
    assert "rounded" not in card
    assert "shadow" not in card  # глубина линиями и яркостью, а не тенями
    assert "rounded-input" in component("input")
    assert "uppercase" in component("label")
    assert "rounded-full" in component("badge")
    assert "uppercase" in component("badge")


# ------------------------------------------------------------------------------------ заголовки
def test_headings_are_medium_not_bold() -> None:
    offenders: list[str] = []
    for template in TEMPLATES:
        for tag, classes in re.findall(
            r"<(h[12])\b[^>]*class=\"([^\"]*)\"", template.read_text(encoding="utf-8")
        ):
            if re.search(r"(?<![\w:-])font-(bold|semibold)(?![\w-])", classes):
                offenders.append(f"{template.name}: {tag}")
    assert not offenders, offenders


# ------------------------------------------------------------------------------------ главная
async def test_home_hero_is_full_width_without_images(client: httpx.AsyncClient) -> None:
    page = (await client.get("/")).text
    hero_start = page.index('<section class="bg-gradient-to-b')
    container = page.index("max-w-[1280px] px-4 py-8")
    assert hero_start < container  # блок на всю ширину стоит над контейнером содержимого
    hero = page[hero_start : page.index("</section>", hero_start)]
    # Только логотипы брендов: фото мастерской появится позже, места под него пока нет.
    assert hero.count("<img") == hero.count('<img src="/static/brands/')
    assert 'href="/shop"' in hero
    assert 'href="/repair#repair-box"' in hero
    assert "<h1" in hero


async def test_home_repair_band_is_full_width_and_keeps_its_link(client: httpx.AsyncClient) -> None:
    page = (await client.get("/")).text
    band_start = page.index('aria-label="Заявка на ремонт"')
    assert band_start > page.index("max-w-[1280px] px-4 py-8")  # после контейнера содержимого
    band = page[band_start : page.index("</section>", band_start)]
    assert "Не работает что-то из топливной аппаратуры?" in band
    assert 'href="/repair#repair-box"' in band
    assert "Оставить заявку" in band


async def test_content_pages_keep_the_same_structure(client: httpx.AsyncClient) -> None:
    for path in ("/shop", "/repair", "/about", "/login"):
        page = (await client.get(path)).text
        assert page.count("<main>") == 1, path
        assert page.count("max-w-[1280px] px-4 py-8") == 1, path  # один контейнер содержимого
        assert "<header" in page, path
        assert "<footer" in page, path


# ------------------------------------------------------------------------------------ страница оплаты
def test_payment_page_follows_the_same_style() -> None:
    css = (ROOT / "services" / "payment_stub" / "app" / "static" / "style.css").read_text(
        encoding="utf-8"
    )
    assert "prefers-color-scheme" not in css  # тёмная по умолчанию, как сайт
    assert "--bg: #263238" in css
    assert "text-transform: uppercase" in css
    assert not re.search(r"border-radius:\s*(?!0\b|50%|999px)\d", css), (
        "углы страницы оплаты должны быть резкими"
    )


# ------------------------------------------------------------------------------------ бейджи
async def test_condition_badges_are_light_green_and_light_yellow(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.fake_api import INJECTORS

    monkeypatch.setitem(INJECTORS, 2, {**INJECTORS[2], "is_active": True})
    page = (await client.get("/shop")).text
    assert 'bg-tone-5 text-slate-900">Новая<' in page  # «новая» светло-зелёная
    assert 'bg-tone-1 text-slate-900">Восстановленная<' in page  # «восстановленная» светло-жёлтая
    card = (await client.get("/shop/bosch-0445110183-1")).text
    assert 'bg-tone-5 text-slate-900">Новая<' in card


async def test_other_product_badges_lie_between_yellow_and_green(client: httpx.AsyncClient) -> None:
    card = (await client.get("/shop/bosch-0445110183-1")).text
    for label, tone in (("Bosch", 2), ("Common Rail", 3), ("Пьезо", 4)):
        assert f'bg-tone-{tone} text-slate-900">{label}<' in card, label


def test_no_dark_red_or_orange_condition_badges_in_templates() -> None:
    for name in ("_card.html", "card.html"):
        text = (WEB / "app" / "templates" / "shop" / name).read_text(encoding="utf-8")
        condition = next(line for line in text.splitlines() if "condition_labels" in line)
        assert "amber" not in condition, name
        assert "brand" not in condition, name
        assert "bg-tone-1" in condition
        assert "bg-tone-5" in condition


def test_status_badges_use_the_yellow_green_scale() -> None:
    for template in TEMPLATES:
        text = template.read_text(encoding="utf-8")
        assert "bg-amber-100" not in text, template.name  # «ожидание» теперь светло-жёлтое
        assert "bg-green-100" not in text, template.name  # «хорошо» теперь светло-зелёное


# ------------------------------------------------------------------------------------ шапка: текущий раздел и ссылки
@pytest.mark.parametrize(
    ("path", "tab"),
    [
        ("/shop", "/shop"),
        ("/shop/bosch-0445110183-1", "/shop"),  # карточка товара относится к магазину
        ("/repair", "/repair"),
        ("/about", "/about"),
    ],
)
async def test_current_tab_is_orange_and_marked_for_screen_readers(
    client: httpx.AsyncClient, path: str, tab: str
) -> None:
    page = (await client.get(path)).text
    assert (
        page.partition("<main")[0].count('aria-current="page"') == 2
    )  # в меню на компьютере и в мобильном меню
    assert f'<a href="{tab}" class="text-brand-400" aria-current="page">' in page
    for other in ("/shop", "/repair", "/about"):
        if other != tab:
            assert f'<a href="{other}" class="hover:text-brand-400">' in page


@pytest.mark.parametrize("path", ["/", "/login", "/register", "/privacy"])
async def test_no_tab_is_highlighted_outside_the_sections(
    client: httpx.AsyncClient, path: str
) -> None:
    page = (await client.get(path)).text
    assert 'aria-current="page"' not in page


def test_current_tab_matches_the_section_and_its_subpages_only() -> None:
    from app.templating import current_tab

    assert current_tab("/shop") == "/shop"
    assert current_tab("/shop/12") == "/shop"
    assert current_tab("/repair") == "/repair"
    assert current_tab("/about") == "/about"
    assert current_tab("/shopping") == ""  # похожее начало адреса не считается
    assert current_tab("/") == ""
    assert current_tab("/cart") == ""


def test_header_link_looks_like_the_button_text() -> None:
    link = component("header-link")
    for part in ("text-sm", "font-bold", "uppercase", "tracking-[0.1em]"):
        assert part in link
    assert "tracking-[0.1em]" in component("btn")  # то же начертание, что у «Регистрация»


async def test_login_link_uses_the_header_link_style(client: httpx.AsyncClient) -> None:
    page = (await client.get("/")).text
    assert '<a href="/login" class="header-link">Войти</a>' in page


async def test_profile_and_logout_use_the_same_style(buyer: httpx.AsyncClient) -> None:
    page = (await buyer.get("/")).text
    assert 'class="header-link" title=' in page  # «Профиль»
    assert '<button class="header-link" type="submit">Выйти</button>' in page


async def test_home_catalog_link_is_as_big_as_the_section_heading(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.new_items = [
        {**INJECTORS[1], "is_new": True}
    ]  # блок «Новинки каталога» виден, только если есть что показать
    page = (await client.get("/")).text
    assert 'text-lg font-medium text-brand-300 hover:underline sm:text-2xl">Весь каталог' in page
    assert '<h2 class="text-2xl font-medium tracking-tight">Новинки каталога</h2>' in page


# ------------------------------------------------------------------------------------ мобильная версия
def test_small_links_get_a_44px_touch_area() -> None:
    """Мелкие ссылки получают класс tap: невидимая область нажатия ~44 px без изменения вёрстки."""
    assert "absolute" in INPUT_CSS
    assert "-inset-y-3" in INPUT_CSS
    base = (WEB / "app" / "templates" / "base.html").read_text(encoding="utf-8")
    # Ссылки футера стоят друг под другом: у них настоящий отступ, иначе области нажатия перекрылись бы.
    assert base.count('class="block py-3 sm:py-0.5 hover:text-white hover:underline"') == 3
    assert "min-h-[44px]" in base  # логотип в шапке


async def test_hero_buttons_stack_on_phone(client: httpx.AsyncClient) -> None:
    page = (await client.get("/")).text
    assert 'class="mt-10 flex flex-col gap-3 sm:flex-row sm:flex-wrap"' in page


def test_field_labels_are_not_smaller_than_12px() -> None:
    assert "text-xs" in component("label")
    assert "text-[11px]" not in component("label")


async def test_shop_filters_collapse_on_phone(client: httpx.AsyncClient) -> None:
    """Фильтры магазина на телефоне свёрнуты под кнопкой; выбранный фильтр раскрывает блок и виден в счётчике."""
    page = (await client.get("/shop")).text
    assert 'id="filter-fields"' in page
    assert 'x-data="{ filters: false }"' in page
    assert re.search(r">\s*Фильтры\s*<", page)
    picked = (await client.get("/shop", params={"condition": "new"})).text
    assert 'x-data="{ filters: true }"' in picked
    assert re.search(r">\s*Фильтры \(1\)\s*<", picked)


def test_inputs_do_not_trigger_zoom_on_iphone() -> None:
    assert "text-base" in component("input")  # 16 px на телефоне
    assert "sm:text-sm" in component("input")


async def test_repair_buttons_lead_to_the_form(client: httpx.AsyncClient) -> None:
    """Кнопки записи ведут к самой заявке, а пункт меню «Ремонт» к началу страницы."""
    for path in ("/", "/about", "/request-part"):
        assert 'href="/repair#repair-box"' in (await client.get(path)).text, path
    page = (await client.get("/repair")).text
    assert 'id="repair-box"' in page
    # Скрипт стоит до формы и без defer: иначе браузер сам прыгнул бы к якорю.
    script = '<script src="/static/js/repair_scroll.js?v='
    assert page.index(script) < page.index('id="repair-box"')
    assert 'href="/repair"' in page  # меню


def test_scrollbar_is_always_present() -> None:
    """Без неё короткие страницы шире длинных, и при переходе между ними весь сайт сдвигается."""
    assert "html { overflow-y: scroll; }" in INPUT_CSS
