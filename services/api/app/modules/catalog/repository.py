"""SQL каталога. Фильтры и поиск собираются здесь, сервис видит только понятные параметры."""

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, and_, case, delete, or_, select, true, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, raiseload

from app.modules.catalog.models import (
    Engine,
    Injector,
    InjectorActuator,
    InjectorCondition,
    InjectorType,
    Manufacturer,
    ProductClass,
    VehicleCategory,
    class_manufacturers,
    injector_analogs,
)
from app.modules.vehicles.numbers import engines_for_number, numbers_by_oe, numbers_for_engine
from app.modules.vehicles.russian_names import query_variants

_NON_ALNUM = re.compile(r"[^0-9A-Za-z]")
MIN_SEARCH_LENGTH = 3  # триграммный индекс работает с 3 символов


def _has_slug(
    column: InstrumentedAttribute[Any],
    model: type[ProductClass | Manufacturer | InjectorType | InjectorActuator],
    slug: str,
) -> ColumnElement[bool]:
    """Ссылка на значение справочника по его slug. IN, а не равенство: у типов и приводов slug уникален только в пределах
    класса, и одноимённый тип форсунок и ТНВД дал бы две строки (ошибка запроса)."""
    return column.in_(select(model.id).where(model.slug == slug))


# Двигатели нужны только карточке. raiseload: забытое обращение к ним в списке сразу даст ошибку, а не лишний запрос.
_WITHOUT_ENGINES = raiseload(Injector.engines)


def _engine_named(text: str) -> ColumnElement[bool]:
    """Все слова есть в названии двигателя, в любом порядке: «bmw 2.0d» находит «BMW N47 2.0d»."""
    return and_(true(), *(Engine.name.icontains(word, autoescape=True) for word in text.split()))


def normalize_oem(value: str) -> str:
    """'0 445-110 183' -> '0445110183': пробелы, дефисы и регистр не влияют на поиск артикула."""
    return _NON_ALNUM.sub("", value).upper()


@dataclass(frozen=True)
class InjectorFilter:
    product_class: str | None = None  # slug класса товаров
    manufacturer: str | None = None  # slug производителя
    type: str | None = None  # slug типа форсунки
    condition: InjectorCondition | None = None
    actuator: str | None = None  # slug привода клапана
    vehicle_categories: tuple[int, ...] = ()  # любой из указанных типов техники
    engine_id: int | None = None  # подходит к двигателю (подбор для «моего автомобиля»)
    q: str | None = None  # поиск по артикулу или применимости
    include_inactive: bool = False  # только для администратора: показывать и снятые с продажи


@dataclass(frozen=True)
class StockSnapshot:
    """Что известно о товаре в момент резервирования (цена фиксируется в заказе именно отсюда)."""

    oem_number: str
    title: str
    price_kopecks: int
    cash_price_kopecks: int | None = None


class CatalogRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_injectors(
        self, flt: InjectorFilter, after_id: int | None, limit: int
    ) -> list[Injector]:
        stmt = select(Injector).options(_WITHOUT_ENGINES)
        if not flt.include_inactive:
            stmt = stmt.where(Injector.is_active.is_(True))

        if flt.product_class:
            stmt = stmt.where(_has_slug(Injector.class_id, ProductClass, flt.product_class))
        if flt.manufacturer:
            stmt = stmt.where(_has_slug(Injector.manufacturer_id, Manufacturer, flt.manufacturer))
        if flt.type:
            stmt = stmt.where(_has_slug(Injector.type_id, InjectorType, flt.type))
        if flt.condition:
            stmt = stmt.where(Injector.condition == flt.condition)
        if flt.vehicle_categories:
            stmt = stmt.where(
                Injector.vehicle_categories.any(VehicleCategory.id.in_(flt.vehicle_categories))
            )
        if flt.engine_id:
            # Подходит, если администратор указал двигатель у товара или номер детали есть в базе знаний по технике.
            stmt = stmt.where(
                or_(
                    Injector.engines.any(Engine.id == flt.engine_id),
                    Injector.oem_normalized.in_(numbers_for_engine(flt.engine_id)),
                )
            )
        if flt.actuator:
            stmt = stmt.where(_has_slug(Injector.actuator_id, InjectorActuator, flt.actuator))
        if flt.q:
            stmt = stmt.where(self._search_condition(flt.q))

        # Keyset-пагинация: «следующие N после последнего id». В отличие от OFFSET стоимость не растёт
        # с номером страницы, а добавление товаров между запросами не создаёт дублей и пропусков.
        if after_id is not None:
            stmt = stmt.where(Injector.id > after_id)
        stmt = stmt.order_by(Injector.id).limit(limit)

        result = await self._session.execute(stmt)
        return list(result.scalars().unique())

    @staticmethod
    def _search_condition(q: str):  # type: ignore[no-untyped-def]
        conditions = []
        normalized = normalize_oem(q)
        if len(normalized) >= MIN_SEARCH_LENGTH:
            # contains(autoescape=True) экранирует % и _ из пользовательского ввода.
            conditions.append(Injector.oem_normalized.contains(normalized, autoescape=True))
            # Номер автопроизводителя (03L130277B): ищут чаще всего именно его.
            conditions.append(Injector.oem_normalized.in_(numbers_by_oe(normalized)))
            # Артикул, набранный русскими буквами: «а2с59513556».
            conditions += [
                Injector.oem_normalized.contains(variant, autoescape=True)
                for variant in map(normalize_oem, query_variants(q))
                if len(variant) >= MIN_SEARCH_LENGTH
            ]
        text_query = q.strip()
        if len(text_query) >= MIN_SEARCH_LENGTH:
            conditions += [
                Injector.engines.any(_engine_named(text))
                for text in (text_query, *query_variants(text_query))
            ]
        # Короткий запрос ничего не находит: возвращаем заведомо ложное условие, а не весь каталог.
        return or_(*conditions) if conditions else Injector.id < 0

    async def list_new(self, limit: int, product_class: str | None = None) -> list[Injector]:
        """Новинки: активные товары с отметкой, недавно отмеченные первыми (при желании только одного класса)."""
        stmt = (
            select(Injector)
            .options(_WITHOUT_ENGINES)
            .where(Injector.is_active.is_(True), Injector.new_at.is_not(None))
        )
        if product_class:
            stmt = stmt.where(_has_slug(Injector.class_id, ProductClass, product_class))
        stmt = stmt.order_by(Injector.new_at.desc(), Injector.id.desc()).limit(limit)
        return list((await self._session.execute(stmt)).scalars().unique())

    async def sitemap(self, limit: int) -> list[tuple[int, str, str, datetime]]:
        rows = await self._session.execute(
            select(Injector.id, Injector.oem_number, Manufacturer.slug, Injector.updated_at)
            .join(Manufacturer, Manufacturer.id == Injector.manufacturer_id)
            .where(Injector.is_active.is_(True))
            .order_by(Injector.id)
            .limit(limit)
        )
        return [(row[0], row[1], row[2], row[3]) for row in rows]

    async def analogs_of(self, injector_id: int, *, only_active: bool = True) -> list[Injector]:
        """Товары, связанные с этим как аналоги (в обе стороны): сначала оригиналы, затем аналоги."""
        pair = injector_analogs
        neighbors = select(
            case((pair.c.injector_id == injector_id, pair.c.analog_id), else_=pair.c.injector_id)
        ).where(or_(pair.c.injector_id == injector_id, pair.c.analog_id == injector_id))
        stmt = select(Injector).options(_WITHOUT_ENGINES).where(Injector.id.in_(neighbors))
        if only_active:
            stmt = stmt.where(Injector.is_active.is_(True))
        stmt = stmt.order_by(Injector.is_analog, Injector.id)
        return list((await self._session.execute(stmt)).scalars().unique())

    async def add_analog_pair(self, first: int, second: int) -> None:
        """Связывает два товара; пара хранится один раз (меньший id первым), повтор безопасен."""
        low, high = sorted((first, second))
        await self._session.execute(
            pg_insert(injector_analogs)
            .values(injector_id=low, analog_id=high)
            .on_conflict_do_nothing()
        )

    async def remove_analog_pair(self, first: int, second: int) -> None:
        low, high = sorted((first, second))
        await self._session.execute(
            delete(injector_analogs).where(
                injector_analogs.c.injector_id == low, injector_analogs.c.analog_id == high
            )
        )

    async def get_injector(
        self, injector_id: int, *, only_active: bool = True, for_update: bool = False
    ) -> Injector | None:
        stmt = select(Injector).where(Injector.id == injector_id)
        if only_active:
            stmt = stmt.where(Injector.is_active.is_(True))
        if for_update:
            # Блокировка строки: параллельное резервирование (условный UPDATE) дождётся конца правки.
            stmt = stmt.with_for_update(of=Injector)
        result = await self._session.execute(stmt)
        return result.scalars().unique().one_or_none()

    async def list_vehicle_categories(self) -> list[VehicleCategory]:
        stmt = select(VehicleCategory).order_by(VehicleCategory.position, VehicleCategory.id)
        return list((await self._session.execute(stmt)).scalars())

    async def search_engines(self, q: str, limit: int) -> list[Engine]:
        """Двигатели справочника по части названия (для автодополнения в форме автомобиля)."""
        stmt = (
            select(Engine)
            .where(or_(*(_engine_named(text) for text in (q, *query_variants(q)))))
            .order_by(Engine.key.is_(None), Engine.name)  # сначала двигатели базы знаний
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars())

    async def known_engines(self, oem_normalized: str) -> list[Engine]:
        """Двигатели из базы знаний по технике, к которым подходит деталь с этим номером."""
        return list((await self._session.execute(engines_for_number(oem_normalized))).scalars())

    async def list_classes(self) -> list[ProductClass]:
        stmt = select(ProductClass).order_by(ProductClass.position, ProductClass.id)
        return list((await self._session.execute(stmt)).scalars())

    async def list_types(self, product_class: str | None = None) -> list[InjectorType]:
        stmt = select(InjectorType).order_by(InjectorType.position, InjectorType.id)
        if product_class:
            stmt = stmt.join(ProductClass, ProductClass.id == InjectorType.class_id).where(
                ProductClass.slug == product_class
            )
        return list((await self._session.execute(stmt)).scalars())

    async def list_actuators(self, product_class: str | None = None) -> list[InjectorActuator]:
        stmt = select(InjectorActuator).order_by(InjectorActuator.position, InjectorActuator.id)
        if product_class:
            stmt = stmt.join(ProductClass, ProductClass.id == InjectorActuator.class_id).where(
                ProductClass.slug == product_class
            )
        return list((await self._session.execute(stmt)).scalars())

    async def list_manufacturers(self, product_class: str | None = None) -> list[Manufacturer]:
        stmt = select(Manufacturer).order_by(Manufacturer.name)
        if product_class:
            stmt = (
                stmt.join(
                    class_manufacturers, class_manufacturers.c.manufacturer_id == Manufacturer.id
                )
                .join(ProductClass, ProductClass.id == class_manufacturers.c.class_id)
                .where(ProductClass.slug == product_class)
            )
        return list((await self._session.execute(stmt)).scalars())

    async def reserve_stock(self, injector_id: int, quantity: int) -> StockSnapshot | None:
        """Резервирует товар одним условным UPDATE. None, если товара нет, он снят с продажи или не хватает.

        `WHERE stock >= :n` и вычитание выполняются в БД атомарно: два покупателя, борющиеся за последнюю
        единицу, не могут оба пройти (строка блокируется на время UPDATE, второй видит уже уменьшенный остаток).
        RETURNING отдаёт цену на момент самого резерва, поэтому заказ получает согласованную с резервом цену.
        """
        result = await self._session.execute(
            update(Injector)
            .where(
                Injector.id == injector_id,
                Injector.is_active.is_(True),
                Injector.stock >= quantity,
            )
            .values(stock=Injector.stock - quantity)
            .returning(
                Injector.oem_number,
                Injector.title,
                Injector.price_kopecks,
                Injector.cash_price_kopecks,
            )
        )
        row = result.one_or_none()
        if row is None:
            return None
        return StockSnapshot(
            oem_number=row.oem_number,
            title=row.title,
            price_kopecks=row.price_kopecks,
            cash_price_kopecks=row.cash_price_kopecks,
        )

    async def release_stock(self, injector_id: int, quantity: int) -> None:
        """Возвращает ранее зарезервированный товар на склад."""
        await self._session.execute(
            update(Injector)
            .where(Injector.id == injector_id)
            .values(stock=Injector.stock + quantity)
        )
