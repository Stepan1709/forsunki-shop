"""Справочники каталога, которые ведёт администратор: производители, типы форсунок, приводы клапана.

Все три устроены одинаково (название, стабильный slug, число товаров, которые значение используют), поэтому
управление написано один раз и параметризуется описанием справочника (`DictionarySpec`). Значение, которое
используется у товаров, удалить нельзя: сначала администратор меняет его у этих товаров. Любое изменение сбрасывает
кэш каталога (версией), поэтому фильтры и карточки на сайте показывают новые названия сразу.
"""

import re
from dataclasses import dataclass
from typing import Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.core.cache import Cache
from app.core.errors import ConflictError, NotFoundError
from app.modules.catalog.models import Injector, InjectorActuator, InjectorType, Manufacturer
from app.modules.catalog.schemas import DictionaryAdminOut, MoveDirection

log = structlog.get_logger("catalog")

# Транслитерация для slug: названия могут быть кириллическими («Электромагнитная»), а адрес и фильтр латиницей.
_TRANSLIT = dict(
    zip(
        "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
        [
            "a",
            "b",
            "v",
            "g",
            "d",
            "e",
            "e",
            "zh",
            "z",
            "i",
            "y",
            "k",
            "l",
            "m",
            "n",
            "o",
            "p",
            "r",
            "s",
            "t",
            "u",
            "f",
            "h",
            "ts",
            "ch",
            "sh",
            "sch",
            "",
            "y",
            "",
            "e",
            "yu",
            "ya",
        ],
        strict=True,
    )
)
_NOT_SLUG = re.compile(r"[^a-z0-9]+")


def slugify(name: str) -> str:
    """'Common Rail' -> 'common-rail', 'Электромагнитная' -> 'elektromagnitnaya'."""
    lowered = "".join(_TRANSLIT.get(ch, ch) for ch in name.strip().lower())
    return _NOT_SLUG.sub("-", lowered).strip("-") or "item"


@dataclass(frozen=True)
class DictionarySpec:
    key: str  # часть адреса: /admin/catalog/<key>
    model: Any  # Manufacturer | InjectorType | InjectorActuator
    fk: InstrumentedAttribute[Any]  # колонка товара, которая ссылается на справочник
    title: str  # как называем значение в сообщениях: «Производитель»
    ordered: bool  # есть ли ручной порядок (position); у производителей список по алфавиту


MANUFACTURERS = DictionarySpec(
    "manufacturers", Manufacturer, Injector.manufacturer_id, "Производитель", False
)
TYPES = DictionarySpec("types", InjectorType, Injector.type_id, "Тип форсунки", True)
ACTUATORS = DictionarySpec("actuators", InjectorActuator, Injector.actuator_id, "Привод", True)
SPECS = {spec.key: spec for spec in (MANUFACTURERS, TYPES, ACTUATORS)}


class DictionaryAdminService:
    def __init__(self, session: AsyncSession, cache: Cache, spec: DictionarySpec) -> None:
        self._session = session
        self._cache = cache
        self._spec = spec

    async def _changed(self) -> None:
        await self._session.commit()
        await self._cache.bump_version()

    def _order(self) -> list[Any]:
        model = self._spec.model
        if self._spec.ordered:
            return [model.position, model.id]
        return [model.name]

    async def list(self) -> list[DictionaryAdminOut]:
        model = self._spec.model
        count = func.count(Injector.id)
        stmt = (
            select(model, count)
            .outerjoin(Injector, self._spec.fk == model.id)
            .group_by(model.id)
            .order_by(*self._order())
        )
        rows = (await self._session.execute(stmt)).all()
        return [
            DictionaryAdminOut(
                id=item.id,
                name=item.name,
                slug=item.slug,
                position=item.position if self._spec.ordered else None,
                injectors_count=n,
            )
            for item, n in rows
        ]

    async def _get(self, item_id: int) -> Any:
        item = await self._session.get(self._spec.model, item_id)
        if item is None:
            raise NotFoundError(f"{self._spec.title}: значение не найдено")
        return item

    async def _ensure_name_free(self, name: str, except_id: int | None = None) -> None:
        model = self._spec.model
        stmt = select(model.id).where(func.lower(model.name) == name.lower())
        if except_id is not None:
            stmt = stmt.where(model.id != except_id)
        if (await self._session.execute(stmt)).first() is not None:
            raise ConflictError(f"{self._spec.title} «{name}» уже есть в списке")

    async def _free_slug(self, name: str) -> str:
        model = self._spec.model
        base = slugify(name)
        slug, n = base, 1
        while (await self._session.execute(select(model.id).where(model.slug == slug))).first():
            n += 1
            slug = f"{base}-{n}"
        return slug

    async def create(self, name: str) -> DictionaryAdminOut:
        name = name.strip()
        if len(name) < 2:
            raise ConflictError("Название не короче 2 символов")
        await self._ensure_name_free(name)
        model = self._spec.model
        values: dict[str, Any] = {"name": name, "slug": await self._free_slug(name)}
        if self._spec.ordered:
            last = (await self._session.execute(select(func.max(model.position)))).scalar()
            values["position"] = (last or 0) + 1
        item = model(**values)
        self._session.add(item)
        await self._changed()
        log.info("dictionary_item_created", dictionary=self._spec.key, item_id=item.id)
        return DictionaryAdminOut(
            id=item.id,
            name=item.name,
            slug=item.slug,
            position=getattr(item, "position", None) if self._spec.ordered else None,
            injectors_count=0,
        )

    async def rename(self, item_id: int, name: str) -> None:
        """Меняет название; slug остаётся прежним, чтобы не ломать сохранённые адреса фильтров."""
        item = await self._get(item_id)
        name = name.strip()
        if len(name) < 2:
            raise ConflictError("Название не короче 2 символов")
        await self._ensure_name_free(name, except_id=item_id)
        item.name = name
        await self._changed()
        log.info("dictionary_item_renamed", dictionary=self._spec.key, item_id=item_id)

    async def delete(self, item_id: int) -> None:
        item = await self._get(item_id)
        used = (
            await self._session.execute(
                select(func.count(Injector.id)).where(self._spec.fk == item_id)
            )
        ).scalar_one()
        if used:
            raise ConflictError(
                f"{self._spec.title} «{item.name}» используется у товаров ({used}): "
                "сначала смените его у этих товаров"
            )
        await self._session.delete(item)
        await self._changed()
        log.info("dictionary_item_deleted", dictionary=self._spec.key, item_id=item_id)

    async def move(self, item_id: int, direction: MoveDirection) -> None:
        """Меняет значение местами с соседним по порядку; на краю списка ничего не происходит."""
        if not self._spec.ordered:
            raise ConflictError("У этого списка порядок задаётся по алфавиту")
        model = self._spec.model
        rows = list(
            (
                await self._session.execute(select(model).order_by(model.position, model.id))
            ).scalars()
        )
        index = next((n for n, r in enumerate(rows) if r.id == item_id), None)
        if index is None:
            raise NotFoundError(f"{self._spec.title}: значение не найдено")
        other = index - 1 if direction == "up" else index + 1
        if not 0 <= other < len(rows):
            return
        a, b = rows[index], rows[other]
        a.position, b.position = b.position, a.position
        if a.position == b.position:  # позиции совпали из-за ручной правки: разводим
            b.position = a.position + (1 if direction == "up" else -1)
        await self._changed()
