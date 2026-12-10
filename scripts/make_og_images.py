"""Картинки для превью ссылки в мессенджерах и соцсетях (Open Graph): баннер 1200x630 и квадрат 600x600.

Запускается вручную, когда меняется логотип или подпись, а готовые PNG лежат в репозитории (сайт ничего не генерирует):

    uv run --with pillow python scripts/make_og_images.py

Pillow нужен только для этого скрипта и в зависимости проекта не входит. Шрифт DejaVu Sans Bold (свободная лицензия, есть в
Linux; путь можно задать переменной FONT_BOLD), цвета как на сайте: графит #263238, оранжевая линия #FF3D00 (как у шапки).
"""

import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
BRAND = ROOT / "services" / "web" / "app" / "static" / "brand"
FONT_BOLD = os.environ.get("FONT_BOLD", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
FONT_REGULAR = os.environ.get("FONT_REGULAR", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")

GRAPHITE = (38, 50, 56)  # #263238, фон сайта
ORANGE = (255, 61, 0)  # #FF3D00
WHITE = (255, 255, 255)
LIGHT = (205, 210, 213)  # #CDD2D5, вторичный текст

NAME = "FORSUNKI"
TAGLINE = ("Дизельные форсунки:", "продажа и ремонт")  # две строки: в одну подпись не помещается


def spaced_width(
    draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, spacing: int
) -> int:
    return sum(int(draw.textlength(ch, font=font)) + spacing for ch in text) - spacing


def draw_spaced(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int],
    spacing: int,
) -> None:
    """Текст с разрядкой, как заголовок в шапке сайта."""
    x, y = xy
    for ch in text:
        draw.text((x, y), ch, font=font, fill=fill)
        x += int(draw.textlength(ch, font=font)) + spacing


def logo(size: int) -> Image.Image:
    return Image.open(BRAND / "logo-512.png").convert("RGBA").resize((size, size), Image.LANCZOS)


def banner() -> Image.Image:
    """1200x630 (отношение 1,91:1): большое окно превью."""
    image = Image.new("RGB", (1200, 630), GRAPHITE)
    draw = ImageDraw.Draw(image)
    mark = logo(300)
    image.paste(mark, (90, (630 - 300) // 2 - 6), mark)
    name_font = ImageFont.truetype(FONT_BOLD, 92)
    tag_font = ImageFont.truetype(FONT_REGULAR, 38)
    x = 450
    draw_spaced(draw, (x, 205), NAME, name_font, WHITE, 8)
    draw.rectangle((x, 330, x + 120, 336), fill=ORANGE)
    for i, line in enumerate(TAGLINE):
        draw.text((x, 360 + i * 52), line, font=tag_font, fill=LIGHT)
    draw.rectangle((0, 630 - 14, 1200, 630), fill=ORANGE)
    return image


def square() -> Image.Image:
    """600x600: маленькое окно превью (миниатюра рядом с текстом)."""
    image = Image.new("RGB", (600, 600), GRAPHITE)
    draw = ImageDraw.Draw(image)
    mark = logo(340)
    image.paste(mark, ((600 - 340) // 2, 70), mark)
    name_font = ImageFont.truetype(FONT_BOLD, 54)
    width = spaced_width(draw, NAME, name_font, 6)
    draw_spaced(draw, ((600 - width) // 2, 440), NAME, name_font, WHITE, 6)
    draw.rectangle((0, 600 - 12, 600, 600), fill=ORANGE)
    return image


def main() -> None:
    banner().save(BRAND / "og-image.png", optimize=True)
    square().save(BRAND / "og-image-square.png", optimize=True)
    print("готово: og-image.png (1200x630), og-image-square.png (600x600)")


if __name__ == "__main__":
    main()
