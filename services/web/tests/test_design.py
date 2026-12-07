"""Стиль сайта: тёмная графитовая сцена, резкие углы, заглавные буквы у кнопок и меню, полноширинные блоки на главной."""

import re
from pathlib import Path

import httpx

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
    assert re.search(r"<header class=\"[^\"]*bg-slate-950", base)
    assert re.search(r"<footer class=\"[^\"]*bg-slate-950", base)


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
    assert "<img" not in hero  # фото мастерской появится позже, места под него пока нет
    assert 'href="/shop"' in hero
    assert 'href="/repair"' in hero
    assert "<h1" in hero


async def test_home_repair_band_is_full_width_and_keeps_its_link(client: httpx.AsyncClient) -> None:
    page = (await client.get("/")).text
    band_start = page.index('aria-label="Заявка на ремонт"')
    assert band_start > page.index("max-w-[1280px] px-4 py-8")  # после контейнера содержимого
    band = page[band_start : page.index("</section>", band_start)]
    assert "Форсунка не работает?" in band
    assert 'href="/repair"' in band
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
