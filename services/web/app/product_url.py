"""Адрес страницы товара: `/shop/bosch-0445110183-12` (производитель, артикул, номер).

Товар находится по номеру в конце, слова перед ним для людей и поисковиков. Номер нужен: один артикул бывает у нового,
восстановленного и аналога. Если слова не совпали (товар переименовали, ссылка старая или с опечаткой), страница
перенаправляет на правильный адрес.
"""

import re
from typing import Any

MAX_ID = 2**31 - 1  # номер больше не поместится в колонку БД: такого товара точно нет

_ADDRESS = re.compile(r"(?:[^/]*-)?(\d{1,10})")


def product_path(item_id: int, manufacturer_slug: str, oem_number: str) -> str:
    # В артикулах бывают пробелы, точки и дефисы; кириллица в адресе превратилась бы в проценты.
    number = re.sub(r"[^a-z0-9]", "", oem_number.lower())
    return "/shop/" + "-".join(x for x in (manufacturer_slug, number, str(item_id)) if x)


def product_url(item: dict[str, Any]) -> str:
    return product_path(item["id"], item["manufacturer"]["slug"], item["oem_number"])


def product_id(address: str) -> int | None:
    found = _ADDRESS.fullmatch(address)
    if found is None:
        return None
    value = int(found.group(1))
    return value if 1 <= value <= MAX_ID else None
