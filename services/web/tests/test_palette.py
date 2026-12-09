"""Фирменная палитра: на сайте только цвета логотипа (оранжевый, графит, белый, светло-серый), читаемый контраст.

Тесты читают исходники (шаблоны, стили, конфигурацию Tailwind), поэтому ловят постороннее имя цвета (например,
фиолетовый) ещё до сборки образа и не дают случайно ухудшить контраст.
"""

import re
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1]
ROOT = WEB.parents[1]
CONFIG = (WEB / "tailwind.config.js").read_text(encoding="utf-8")

# Цвета, которых на сайте быть не должно: стандартные семейства Tailwind вне нашей палитры.
FORBIDDEN = "purple|indigo|blue|fuchsia|pink|rose|teal|cyan|lime|emerald|yellow|orange|gray|zinc|neutral|stone"
UTILITIES = "bg|text|border|ring|divide|from|to|via|fill|stroke|outline|decoration|shadow|accent|placeholder"
FORBIDDEN_CLASS = re.compile(rf"(?<![\w-])(?:{UTILITIES})-(?:{FORBIDDEN})-\d{{2,3}}")
HEX = re.compile(r"#[0-9a-fA-F]{6}\b")

# Шесть цветов логотипа.
LOGO = {"#FF3D00", "#DC2C00", "#37474F", "#263238", "#FFFFFF", "#E0E0E0"}


def scale(name: str) -> dict[int, str]:
    """Шкала цветов из tailwind.config.js (const graphite = {...}, const brand = {...})."""
    block = re.search(rf"const {name} = \{{(.*?)\}};", CONFIG, re.S)
    assert block, f"в tailwind.config.js нет шкалы {name}"
    return {
        int(k): v.upper() for k, v in re.findall(r"(\d+):\s*\"(#[0-9a-fA-F]{6})\"", block.group(1))
    }


GRAPHITE = scale("graphite")
# Бейджи от светло-жёлтого до светло-зелёного: единственные цвета вне логотипа (решение владельца сайта).
TONE = scale("tone")
BRAND = scale("brand")
ALLOWED = LOGO | set(GRAPHITE.values()) | set(BRAND.values()) | set(TONE.values())


def source_files() -> list[Path]:
    files: list[Path] = []
    for folder, patterns in (
        (WEB / "app" / "templates", ["**/*.html"]),
        (WEB / "app", ["*.py", "routes/*.py", "static/input.css"]),
        (ROOT / "services" / "payment_stub" / "app", ["static/style.css", "templates/*.html"]),
        (ROOT / "services" / "api" / "app" / "modules" / "notifications" / "templates", ["*.j2"]),
    ):
        for pattern in patterns:
            files.extend(folder.glob(pattern))
    assert files, "исходники не найдены"
    return files


def luminance(color: str) -> float:
    channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(first: str, second: str) -> float:
    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


# ------------------------------------------------------------------------------------ состав палитры
def test_tailwind_replaces_the_default_colors_instead_of_extending_them() -> None:
    assert re.search(r"theme:\s*\{\s*colors:", CONFIG), "цвета должны задаваться в theme.colors"
    assert not re.search(r"extend:\s*\{\s*colors", CONFIG), (
        "extend.colors вернул бы стандартные цвета"
    )


def test_scales_are_built_around_the_logo_colors() -> None:
    assert BRAND[500] == "#FF3D00"  # оранжевый фона логотипа
    assert BRAND[600] == "#DC2C00"  # его тёмная тень
    assert GRAPHITE[800] == "#37474F"  # левая половина шестерёнки
    assert GRAPHITE[900] == "#263238"  # правая половина шестерёнки
    assert GRAPHITE[200] == "#E0E0E0"  # правая половина ключа


@pytest.mark.parametrize("path", source_files(), ids=lambda p: p.name)
def test_no_foreign_tailwind_colors_in_sources(path: Path) -> None:
    found = FORBIDDEN_CLASS.findall(path.read_text(encoding="utf-8"))
    assert not found, f"{path.name}: посторонние цвета {found}"


@pytest.mark.parametrize("path", source_files(), ids=lambda p: p.name)
def test_every_hex_color_belongs_to_the_palette(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    if path.name == "tailwind.config.js":
        return
    foreign = {c.upper() for c in HEX.findall(text)} - ALLOWED
    assert not foreign, f"{path.name}: цвета вне палитры {sorted(foreign)}"


def test_no_purple_or_violet_left_in_the_sources() -> None:
    for path in source_files():
        text = path.read_text(encoding="utf-8").lower()
        assert "7a5cff" not in text, path.name  # прежний фиолетовый градиент страницы оплаты
        assert "violet-" not in text or path.suffix != ".css", path.name


# ------------------------------------------------------------------------------------ контраст
# Сайт тёмный: фон страницы slate-900, карточки slate-800, шапка и подвал slate-950.
@pytest.mark.parametrize(
    ("foreground", "background", "minimum", "role"),
    [
        ("#FFFFFF", BRAND[600], 4.5, "белый текст на кнопке и оранжевой плашке"),
        ("#FFFFFF", BRAND[700], 4.5, "белый текст на кнопке при наведении"),
        (BRAND[300], GRAPHITE[800], 4.5, "ссылка на карточке"),
        (BRAND[300], GRAPHITE[900], 4.5, "ссылка на фоне страницы"),
        (BRAND[400], GRAPHITE[950], 4.5, "пункт меню при наведении в шапке"),
        (GRAPHITE[300], GRAPHITE[800], 4.5, "второстепенный текст на карточке"),
        (GRAPHITE[300], GRAPHITE[900], 4.5, "второстепенный текст на фоне страницы"),
        (GRAPHITE[300], GRAPHITE[950], 4.5, "текст в подвале"),
        ("#FFFFFF", GRAPHITE[800], 7.0, "основной текст на карточке"),
        (GRAPHITE[50], GRAPHITE[900], 7.0, "основной текст на фоне страницы"),
        ("#FFFFFF", GRAPHITE[950], 7.0, "текст в шапке и на главном блоке"),
        (GRAPHITE[400], GRAPHITE[900], 4.5, "подсказка в поле ввода"),
        (BRAND[200], BRAND[950], 4.5, "сообщение об ошибке"),
        (GRAPHITE[900], "#FFFFFF", 7.0, "кнопка на оранжевой плашке"),
        (GRAPHITE[200], GRAPHITE[900], 7.0, "светло-серый текст на графите"),
        *[(GRAPHITE[900], TONE[n], 7.0, f"текст на бейдже оттенка {n}") for n in TONE],
    ],
)
def test_text_is_readable(foreground: str, background: str, minimum: float, role: str) -> None:
    ratio = contrast(foreground, background)
    assert ratio >= minimum, (
        f"{role}: {foreground} на {background} даёт {ratio:.2f}, нужно {minimum}"
    )


def test_white_on_the_bright_logo_orange_is_not_used_for_small_text() -> None:
    """Белый на #FF3D00 даёт 3,5:1: хватает только для крупного жирного текста, поэтому кнопки на тёмном оттенке."""
    assert contrast("#FFFFFF", "#FF3D00") < 4.5
    css = (WEB / "app" / "static" / "input.css").read_text(encoding="utf-8")
    primary = re.search(r"\.btn-primary \{ @apply ([^;]+);", css)
    assert primary
    assert "bg-brand-600" in primary.group(1)
    assert "bg-brand-500" not in primary.group(1)
