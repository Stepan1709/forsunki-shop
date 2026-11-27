"""Справочники каталога, которые ведёт администратор: классы товаров, типы, приводы клапана, производители.

Устроены похоже (название, стабильный slug, число товаров, которые значение используют), поэтому управление написано
один раз и параметризуется описанием справочника (`DictionarySpec`). Различия:
- классы товаров (форсунки, ТНВД...) общие;
- типы и приводы принадлежат классу: у ТНВД свои, типы форсунок в ТНВД не видны; название и slug уникальны в
  пределах класса;
- производители общие, но привязываются к классам связью «многие ко многим» (один Bosch в форсунках и в ТНВД).
Значение, которое используется у товаров, удалить нельзя: сначала администратор меняет его у этих товаров. Любое
изменение сбрасывает кэш каталога (версией), поэтому сайт показывает новые названия сразу.
"""

import re
from dataclasses import dataclass
from typing import Any

import structlog
from sqlalchemy import and_, delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.core.cache import Cache
from app.core.errors import AppError, ConflictError, NotFoundError
from app.modules.catalog.models import (
    Injector,
    InjectorActuator,
    InjectorType,
    Manufacturer,
    ProductClass,
    class_manufacturers,
)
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
    model: Any  # ProductClass | InjectorType | InjectorActuator | Manufacturer
    fk: InstrumentedAttribute[Any]  # колонка товара, которая ссылается на справочник
    title: str  # как называем значение в сообщениях: «Производитель»
    ordered: bool  # есть ли ручной порядок (position); у производителей список по алфавиту
    scoped: bool = False  # принадлежит классу (типы и приводы)
    manufacturers: bool = False  # привязывается к классам связью (производители)


CLASSES = DictionarySpec("classes", ProductClass, Injector.class_id, "Класс товаров", True)
MANUFACTURERS = DictionarySpec(
    "manufacturers",
    Manufacturer,
    Injector.manufacturer_id,
    "Производитель",
    False,
    manufacturers=True,
)
TYPES = DictionarySpec("types", InjectorType, Injector.type_id, "Тип", True, scoped=True)
ACTUATORS = DictionarySpec(
    "actuators", InjectorActuator, Injector.actuator_id, "Привод", True, scoped=True
)
SPECS = {spec.key: spec for spec in (CLASSES, MANUFACTURERS, TYPES, ACTUATORS)}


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

    async def _require_class(self, class_id: int | None) -> int:
        if class_id is None:
            raise AppError("Укажите класс товаров (class_id)", status_code=422)
        if await self._session.get(ProductClass, class_id) is None:
            raise NotFoundError("Класс товаров не найден")
        return class_id

    # ------------------------------------------------------------------------------------ чтение
    async def list(self, class_id: int | None = None) -> list[DictionaryAdminOut]:
        spec, model = self._spec, self._spec.model
        if spec.scoped:
            class_id = await self._require_class(class_id)
            stmt = (
                select(model, func.count(Injector.id))
                .outerjoin(Injector, spec.fk == model.id)
                .where(model.class_id == class_id)
            )
        elif spec.manufacturers and class_id is not None:
            await self._require_class(class_id)
            stmt = (
                select(model, func.count(Injector.id))
                .join(class_manufacturers, class_manufacturers.c.manufacturer_id == model.id)
                .where(class_manufacturers.c.class_id == class_id)
                .outerjoin(
                    Injector,
                    and_(Injector.manufacturer_id == model.id, Injector.class_id == class_id),
                )
            )
        else:
            stmt = select(model, func.count(Injector.id)).outerjoin(Injector, spec.fk == model.id)
        rows = (await self._session.execute(stmt.group_by(model.id).order_by(*self._order()))).all()
        return [
            DictionaryAdminOut(
                id=item.id,
                name=item.name,
                slug=item.slug,
                position=item.position if spec.ordered else None,
                injectors_count=n,
            )
            for item, n in rows
        ]

    async def _get(self, item_id: int) -> Any:
        item = await self._session.get(self._spec.model, item_id)
        if item is None:
            raise NotFoundError(f"{self._spec.title}: значение не найдено")
        return item

    # ------------------------------------------------------------------------------------ уникальность
    def _same_scope(self, stmt: Any, class_id: int | None) -> Any:
        """Типы и приводы уникальны в пределах класса, остальные справочники глобально."""
        if self._spec.scoped:
            return stmt.where(self._spec.model.class_id == class_id)
        return stmt

    async def _find_by_name(self, name: str, class_id: int | None = None) -> Any | None:
        model = self._spec.model
        stmt = self._same_scope(
            select(model).where(func.lower(model.name) == name.lower()), class_id
        )
        return (await self._session.execute(stmt)).scalars().first()

    async def _ensure_name_free(
        self, name: str, class_id: int | None, except_id: int | None = None
    ) -> None:
        found = await self._find_by_name(name, class_id)
        if found is not None and found.id != except_id:
            raise ConflictError(f"{self._spec.title} «{name}» уже есть в списке")

    async def _free_slug(self, name: str, class_id: int | None) -> str:
        model = self._spec.model
        base = slugify(name)
        slug, n = base, 1
        while (
            await self._session.execute(
                self._same_scope(select(model.id).where(model.slug == slug), class_id)
            )
        ).first():
            n += 1
            slug = f"{base}-{n}"
        return slug

    # ------------------------------------------------------------------------------------ изменения
    async def create(self, name: str, class_id: int | None = None) -> DictionaryAdminOut:
        spec, model = self._spec, self._spec.model
        name = name.strip()
        if len(name) < 2:
            raise ConflictError("Название не короче 2 символов")
        if spec.scoped:
            class_id = await self._require_class(class_id)
        elif spec.manufacturers and class_id is not None:
            await self._require_class(class_id)

        if spec.manufacturers:
            existing = await self._find_by_name(name)
            if existing is not None:
                # Производитель уже есть (возможно, в другом классе): привязываем его к классу, а не дублируем.
                if class_id is None or await self._is_linked(class_id, existing.id):
                    raise ConflictError(f"{spec.title} «{name}» уже есть в списке")
                await self._link(class_id, existing.id)
                await self._changed()
                return DictionaryAdminOut(
                    id=existing.id, name=existing.name, slug=existing.slug, injectors_count=0
                )
        else:
            await self._ensure_name_free(name, class_id)

        values: dict[str, Any] = {"name": name, "slug": await self._free_slug(name, class_id)}
        if spec.scoped:
            values["class_id"] = class_id
        if spec.ordered:
            last_stmt = select(func.max(model.position))
            last = (await self._session.execute(self._same_scope(last_stmt, class_id))).scalar()
            values["position"] = (last or 0) + 1
        item = model(**values)
        self._session.add(item)
        await self._session.flush()
        if spec.manufacturers and class_id is not None:
            await self._link(class_id, item.id)
        await self._changed()
        log.info("dictionary_item_created", dictionary=spec.key, item_id=item.id)
        return DictionaryAdminOut(
            id=item.id,
            name=item.name,
            slug=item.slug,
            position=values.get("position"),
            injectors_count=0,
        )

    async def rename(self, item_id: int, name: str) -> None:
        """Меняет название; slug остаётся прежним, чтобы не ломать сохранённые адреса фильтров."""
        item = await self._get(item_id)
        name = name.strip()
        if len(name) < 2:
            raise ConflictError("Название не короче 2 символов")
        await self._ensure_name_free(name, getattr(item, "class_id", None), except_id=item_id)
        item.name = name
        await self._changed()
        log.info("dictionary_item_renamed", dictionary=self._spec.key, item_id=item_id)

    async def delete(self, item_id: int) -> None:
        spec = self._spec
        item = await self._get(item_id)
        used = (
            await self._session.execute(select(func.count(Injector.id)).where(spec.fk == item_id))
        ).scalar_one()
        if used:
            raise ConflictError(
                f"{spec.title} «{item.name}» используется у товаров ({used}): "
                "сначала смените его у этих товаров"
            )
        if spec is CLASSES:
            inside = 0
            for model in (InjectorType, InjectorActuator):
                inside += (
                    await self._session.execute(
                        select(func.count(model.id)).where(model.class_id == item_id)
                    )
                ).scalar_one()
            if inside:
                raise ConflictError(
                    f"В классе «{item.name}» есть типы или приводы ({inside}): сначала удалите их"
                )
        await self._session.delete(item)
        await self._changed()
        log.info("dictionary_item_deleted", dictionary=spec.key, item_id=item_id)

    async def move(self, item_id: int, direction: MoveDirection) -> None:
        """Меняет значение местами с соседним по порядку; на краю списка ничего не происходит."""
        if not self._spec.ordered:
            raise ConflictError("У этого списка порядок задаётся по алфавиту")
        model = self._spec.model
        item = await self._get(item_id)
        stmt = select(model).order_by(model.position, model.id)
        if self._spec.scoped:  # порядок считается внутри класса
            stmt = stmt.where(model.class_id == item.class_id)
        rows = list((await self._session.execute(stmt)).scalars())
        index = next(n for n, r in enumerate(rows) if r.id == item_id)
        other = index - 1 if direction == "up" else index + 1
        if not 0 <= other < len(rows):
            return
        a, b = rows[index], rows[other]
        a.position, b.position = b.position, a.position
        if a.position == b.position:  # позиции совпали из-за ручной правки: разводим
            b.position = a.position + (1 if direction == "up" else -1)
        await self._changed()

    # ------------------------------------------------------------------------------------ производители и классы
    async def _is_linked(self, class_id: int, manufacturer_id: int) -> bool:
        found = await self._session.execute(
            select(class_manufacturers.c.class_id).where(
                class_manufacturers.c.class_id == class_id,
                class_manufacturers.c.manufacturer_id == manufacturer_id,
            )
        )
        return found.first() is not None

    async def _link(self, class_id: int, manufacturer_id: int) -> None:
        if not await self._is_linked(class_id, manufacturer_id):
            await self._session.execute(
                insert(class_manufacturers).values(
                    class_id=class_id, manufacturer_id=manufacturer_id
                )
            )

    async def link_manufacturer(self, class_id: int, manufacturer_id: int) -> None:
        """Относит существующего производителя к классу (повтор безопасен)."""
        await self._require_class(class_id)
        await self._get(manufacturer_id)
        await self._link(class_id, manufacturer_id)
        await self._changed()

    async def unlink_manufacturer(self, class_id: int, manufacturer_id: int) -> None:
        """Убирает производителя из класса. Нельзя, пока в классе есть его товары."""
        await self._require_class(class_id)
        manufacturer = await self._get(manufacturer_id)
        used = (
            await self._session.execute(
                select(func.count(Injector.id)).where(
                    Injector.class_id == class_id, Injector.manufacturer_id == manufacturer_id
                )
            )
        ).scalar_one()
        if used:
            raise ConflictError(
                f"У производителя «{manufacturer.name}» есть товары этого класса ({used}): "
                "сначала смените производителя у этих товаров"
            )
        await self._session.execute(
            delete(class_manufacturers).where(
                class_manufacturers.c.class_id == class_id,
                class_manufacturers.c.manufacturer_id == manufacturer_id,
            )
        )
        await self._changed()
