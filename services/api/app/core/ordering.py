"""Ручной порядок строк в списках админки (вопросы, фото, услуги, справочники): поле `position` и кнопки «вверх», «вниз»."""

from collections.abc import Sequence
from typing import Any, Literal

MoveDirection = Literal["up", "down"]


def swap_with_neighbour(items: Sequence[Any], item_id: int, direction: MoveDirection) -> bool:
    """Меняет местами позиции элемента и его соседа; `items` уже в порядке показа и содержит элемент.

    На краю списка возвращает False: менять нечего.
    """
    index = next(n for n, item in enumerate(items) if item.id == item_id)
    other = index - 1 if direction == "up" else index + 1
    if not 0 <= other < len(items):
        return False
    a, b = items[index], items[other]
    a.position, b.position = b.position, a.position
    if (
        a.position == b.position
    ):  # позиции совпали из-за ручной правки: разводим, иначе порядок не изменится
        b.position = a.position + (1 if direction == "up" else -1)
    return True
