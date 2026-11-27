"""Управление товарами для администратора: создание и правка. Список читается мимо кэша."""

from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import Cache
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.storage import ImageStorage
from app.modules.catalog.models import (
    Engine,
    Injector,
    InjectorActuator,
    InjectorType,
    Manufacturer,
    ProductClass,
    VehicleCategory,
    class_manufacturers,
    injector_vehicle_categories,
)
from app.modules.catalog.repository import CatalogRepository, InjectorFilter, normalize_oem
from app.modules.catalog.schemas import (
    AnalogLinkOut,
    InjectorAdminCard,
    InjectorAdminItem,
    InjectorAdminPage,
    InjectorCreate,
    InjectorUpdate,
    ManufacturerOut,
    MoveDirection,
    VehicleCategoryAdminOut,
)
from app.modules.catalog.service import decode_cursor, encode_cursor

log = structlog.get_logger("catalog_admin")

# Поля, которые можно очистить, прислав null (все остальные обязательны, null для них значит «не менять»).
_CLEARABLE_FIELDS = frozenset({"actuator_id", "cash_price_kopecks"})


class CatalogAdminService:
    def __init__(self, session: AsyncSession, cache: Cache, storage: ImageStorage) -> None:
        self._session = session
        self._cache = cache
        self._storage = storage
        self._repo = CatalogRepository(session)

    async def _to_dict(self, injector: Injector, *, details: bool) -> dict[str, Any]:
        # Главное изображение это первое по порядку; остальные только в карточке.
        main = injector.images[0].image_key if injector.images else None
        url = await self._storage.presigned_url(main) if main else None
        data: dict[str, Any] = {
            "id": injector.id,
            "oem_number": injector.oem_number,
            "title": injector.title,
            "product_class": {
                "id": injector.product_class.id,
                "name": injector.product_class.name,
                "slug": injector.product_class.slug,
            },
            "manufacturer": {
                "id": injector.manufacturer.id,
                "name": injector.manufacturer.name,
                "slug": injector.manufacturer.slug,
            },
            "type": {
                "id": injector.type.id,
                "name": injector.type.name,
                "slug": injector.type.slug,
            },
            "condition": injector.condition,
            "actuator": (
                {
                    "id": injector.actuator.id,
                    "name": injector.actuator.name,
                    "slug": injector.actuator.slug,
                }
                if injector.actuator
                else None
            ),
            "price_kopecks": injector.price_kopecks,
            "cash_price_kopecks": injector.cash_price_kopecks,
            "stock": injector.stock,
            "is_new": injector.new_at is not None,
            "is_analog": injector.is_analog,
            "analogs_count": injector.analogs_count,
            "vehicle_categories": [
                {"id": c.id, "name": c.name} for c in injector.vehicle_categories
            ],
            "image_url": url,
            "is_active": injector.is_active,
        }
        if details:
            data["description"] = injector.description
            data["engines"] = [{"id": e.id, "name": e.name} for e in injector.engines]
            data["images"] = [
                {"id": i.id, "url": await self._storage.presigned_url(i.image_key)}
                for i in injector.images
            ]
        return data

    async def list_injectors(
        self, q: str | None, cursor: str | None, limit: int
    ) -> InjectorAdminPage:
        after_id = decode_cursor(cursor) if cursor else None
        rows = await self._repo.list_injectors(
            InjectorFilter(q=q, include_inactive=True), after_id, limit + 1
        )
        page = rows[:limit]
        items = [
            InjectorAdminItem.model_validate(await self._to_dict(r, details=False)) for r in page
        ]
        next_cursor = encode_cursor(page[-1].id) if len(rows) > limit else None
        return InjectorAdminPage(items=items, next_cursor=next_cursor)

    async def get(self, injector_id: int) -> InjectorAdminCard:
        injector = await self._repo.get_injector(injector_id, only_active=False)
        if injector is None:
            raise NotFoundError("Товар не найден")
        return InjectorAdminCard.model_validate(await self._to_dict(injector, details=True))

    async def create(self, data: InjectorCreate) -> InjectorAdminCard:
        if await self._session.get(ProductClass, data.class_id) is None:
            raise NotFoundError("Класс товара не найден")
        if await self._session.get(Manufacturer, data.manufacturer_id) is None:
            raise NotFoundError("Производитель не найден")
        await self._check_refs(data.class_id, data.manufacturer_id, data.type_id, data.actuator_id)
        injector = Injector(
            oem_number=data.oem_number.strip(),
            oem_normalized=normalize_oem(data.oem_number),
            title=data.title.strip(),
            description=data.description,
            manufacturer_id=data.manufacturer_id,
            class_id=data.class_id,
            type_id=data.type_id,
            condition=data.condition,
            actuator_id=data.actuator_id,
            price_kopecks=data.price_kopecks,
            cash_price_kopecks=data.cash_price_kopecks,
            stock=data.stock,
            is_active=data.is_active,
            new_at=datetime.now(UTC) if data.is_new else None,
            is_analog=data.is_analog,
        )
        injector.engines = await self._engines(data.engines)
        injector.vehicle_categories = await self._vehicle_categories(data.vehicle_category_ids)
        self._session.add(injector)
        await self._commit_unique()
        await self._cache.bump_version()
        injector_id = injector.id
        log.info("injector_created", injector_id=injector_id)
        self._session.expire_all()
        return await self.get(injector_id)

    async def update(self, injector_id: int, data: InjectorUpdate) -> InjectorAdminCard:
        injector = await self._repo.get_injector(injector_id, only_active=False, for_update=True)
        if injector is None:
            raise NotFoundError("Товар не найден")
        changes = data.model_dump(exclude_unset=True)
        engines = changes.pop("engines", None)
        category_ids = changes.pop("vehicle_category_ids", None)
        # is_new не колонка: он превращается в new_at. Вынимаем ДО цикла setattr, иначе тот попытался бы записать
        # несуществующий атрибут. Повторное «True» время не меняет: новинка не «подскакивает» наверх блока.
        is_new = changes.pop("is_new", None)
        manufacturer_id = changes.get("manufacturer_id")
        await self._check_refs(
            injector.class_id,
            changes.get("manufacturer_id"),
            changes.get("type_id"),
            changes.get("actuator_id"),
        )
        if (
            manufacturer_id is not None
            and await self._session.get(Manufacturer, manufacturer_id) is None
        ):
            raise NotFoundError("Производитель не найден")
        for field, value in changes.items():
            # null означает «не менять»: обязательные поля нельзя обнулить. Исключение: привод
            # необязателен, поэтому присланный null его очищает (поле присутствует в запросе явно).
            if value is not None or field in _CLEARABLE_FIELDS:
                setattr(injector, field, value)
        # Итоговая пара цен проверяется после применения изменений: нельзя поднять цену за наличные выше обычной
        # и опустить обычную ниже цены за наличные (ограничение БД поймало бы это позже и менее понятно).
        if (
            injector.cash_price_kopecks is not None
            and injector.cash_price_kopecks > injector.price_kopecks
        ):
            raise AppError("Цена при получении не может быть выше обычной", status_code=422)
        if is_new is True and injector.new_at is None:
            injector.new_at = datetime.now(UTC)
        elif is_new is False:
            injector.new_at = None
        if changes.get("oem_number") is not None:
            injector.oem_number = injector.oem_number.strip()
            injector.oem_normalized = normalize_oem(injector.oem_number)
        if engines is not None:
            injector.engines = await self._engines(engines)
        if category_ids is not None:  # None не трогает, пустой список убирает все типы техники
            injector.vehicle_categories = await self._vehicle_categories(category_ids)
        await self._commit_unique()
        await self._cache.bump_version()
        log.info("injector_updated", injector_id=injector_id, fields=sorted(changes))
        self._session.expire_all()
        return await self.get(injector_id)

    async def _check_refs(
        self,
        class_id: int,
        manufacturer_id: int | None,
        type_id: int | None,
        actuator_id: int | None,
    ) -> None:
        """Тип, привод и производитель должны существовать и относиться к классу товара: типы форсунок не нужны
        ТНВД, а производитель попадает в класс только через страницу «Расширение»."""
        if type_id is not None:
            type_ = await self._session.get(InjectorType, type_id)
            if type_ is None:
                raise NotFoundError("Тип не найден")
            if type_.class_id != class_id:
                raise AppError("Этот тип относится к другому классу товаров", status_code=422)
        if actuator_id is not None:
            actuator = await self._session.get(InjectorActuator, actuator_id)
            if actuator is None:
                raise NotFoundError("Привод не найден")
            if actuator.class_id != class_id:
                raise AppError("Этот привод относится к другому классу товаров", status_code=422)
        if manufacturer_id is not None:
            if await self._session.get(Manufacturer, manufacturer_id) is None:
                raise NotFoundError("Производитель не найден")
            linked = await self._session.execute(
                select(class_manufacturers.c.class_id).where(
                    class_manufacturers.c.class_id == class_id,
                    class_manufacturers.c.manufacturer_id == manufacturer_id,
                )
            )
            if linked.first() is None:
                raise AppError(
                    "Этот производитель не относится к выбранному классу товаров", status_code=422
                )

    # ----------------------------------------------------------------------------------- аналоги
    async def list_analogs(self, injector_id: int) -> list[AnalogLinkOut]:
        """Связанные товары для формы товара (в том числе скрытые): оригиналы первыми."""
        if await self._repo.get_injector(injector_id, only_active=False) is None:
            raise NotFoundError("Товар не найден")
        related = await self._repo.analogs_of(injector_id, only_active=False)
        return [
            AnalogLinkOut(
                id=i.id,
                oem_number=i.oem_number,
                title=i.title,
                manufacturer=ManufacturerOut.model_validate(i.manufacturer),
                is_analog=i.is_analog,
                is_active=i.is_active,
            )
            for i in related
        ]

    async def add_analog(self, injector_id: int, other_id: int) -> None:
        """Связывает два товара как оригинал и аналог. Связь симметрична, повтор безопасен."""
        if injector_id == other_id:
            raise AppError("Товар не может быть аналогом самого себя", status_code=422)
        first = await self._repo.get_injector(injector_id, only_active=False)
        second = await self._repo.get_injector(other_id, only_active=False)
        if first is None or second is None:
            raise NotFoundError("Товар не найден")
        if first.class_id != second.class_id:
            raise AppError("Аналогом может быть только товар того же класса", status_code=422)
        await self._repo.add_analog_pair(injector_id, other_id)
        await self._session.commit()
        await self._cache.bump_version()
        log.info("analog_linked", injector_id=injector_id, other_id=other_id)

    async def remove_analog(self, injector_id: int, other_id: int) -> None:
        await self._repo.remove_analog_pair(injector_id, other_id)
        await self._session.commit()
        await self._cache.bump_version()
        log.info("analog_unlinked", injector_id=injector_id, other_id=other_id)

    async def _engines(self, names: list[str]) -> list[Engine]:
        result: list[Engine] = []
        for name in dict.fromkeys(n.strip() for n in names if n.strip()):
            engine = (
                await self._session.execute(select(Engine).where(Engine.name == name))
            ).scalar_one_or_none()
            if engine is None:
                engine = Engine(name=name)
                self._session.add(engine)
            result.append(engine)
        return result

    async def _commit_unique(self) -> None:
        try:
            await self._session.commit()
        except IntegrityError:
            await self._session.rollback()
            # Единственное ограничение, которое здесь реально нарушается: артикул + состояние уже есть.
            raise ConflictError("Товар с таким артикулом и состоянием уже существует") from None

    # ----------------------------------------------------------------------------------- типы техники
    async def _vehicle_categories(self, ids: list[int]) -> list[VehicleCategory]:
        """Типы техники по id (без повторов, в порядке списка). Неизвестный id это ошибка запроса, а не молчаливый пропуск."""
        unique = list(dict.fromkeys(ids))
        if not unique:
            return []
        rows = list(
            (
                await self._session.execute(
                    select(VehicleCategory)
                    .where(VehicleCategory.id.in_(unique))
                    .order_by(VehicleCategory.position, VehicleCategory.id)
                )
            ).scalars()
        )
        if len(rows) != len(unique):
            raise AppError("Неизвестный тип техники", status_code=422)
        return rows

    async def list_vehicle_categories(self) -> list[VehicleCategoryAdminOut]:
        count = func.count(injector_vehicle_categories.c.injector_id)
        rows = await self._session.execute(
            select(VehicleCategory, count)
            .outerjoin(
                injector_vehicle_categories,
                injector_vehicle_categories.c.category_id == VehicleCategory.id,
            )
            .group_by(VehicleCategory.id)
            .order_by(VehicleCategory.position, VehicleCategory.id)
        )
        return [
            VehicleCategoryAdminOut(id=c.id, name=c.name, position=c.position, injectors_count=n)
            for c, n in rows
        ]

    async def _category_or_404(self, category_id: int) -> VehicleCategory:
        category = await self._session.get(VehicleCategory, category_id)
        if category is None:
            raise NotFoundError("Тип техники не найден")
        return category

    async def _ensure_name_free(self, name: str, *, except_id: int | None = None) -> None:
        """Названия различаются без учёта регистра: «Грузовые» и «грузовые» это один тип."""
        stmt = select(VehicleCategory.id).where(func.lower(VehicleCategory.name) == name.lower())
        if except_id is not None:
            stmt = stmt.where(VehicleCategory.id != except_id)
        if (await self._session.execute(stmt)).first() is not None:
            raise ConflictError("Тип техники с таким названием уже есть")

    async def _categories_changed(self) -> None:
        # Название типа лежит в кэшированных карточках и списках товаров: сбрасываем весь кэш каталога.
        await self._session.commit()
        await self._cache.bump_version()

    async def create_vehicle_category(self, name: str) -> VehicleCategoryAdminOut:
        name = name.strip()
        await self._ensure_name_free(name)
        last = (
            await self._session.execute(select(func.max(VehicleCategory.position)))
        ).scalar_one()
        category = VehicleCategory(name=name, position=(last or 0) + 1)
        self._session.add(category)
        try:
            await self._categories_changed()
        except IntegrityError as exc:  # два одновременных запроса с одним названием
            await self._session.rollback()
            raise ConflictError("Тип техники с таким названием уже есть") from exc
        log.info("vehicle_category_created", category_id=category.id)
        return VehicleCategoryAdminOut(
            id=category.id, name=category.name, position=category.position, injectors_count=0
        )

    async def rename_vehicle_category(self, category_id: int, name: str) -> None:
        category = await self._category_or_404(category_id)
        name = name.strip()
        await self._ensure_name_free(name, except_id=category_id)
        category.name = name
        try:
            await self._categories_changed()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError("Тип техники с таким названием уже есть") from exc
        log.info("vehicle_category_renamed", category_id=category_id)

    async def delete_vehicle_category(self, category_id: int) -> None:
        """Удаляет тип; у форсунок он просто пропадает (связи удаляются каскадом, сами форсунки остаются)."""
        category = await self._category_or_404(category_id)
        await self._session.delete(category)
        await self._categories_changed()
        log.info("vehicle_category_deleted", category_id=category_id)

    async def move_vehicle_category(self, category_id: int, direction: MoveDirection) -> None:
        """Меняет тип местами с соседним по порядку; на краю списка ничего не происходит."""
        rows = list(
            (
                await self._session.execute(
                    select(VehicleCategory).order_by(VehicleCategory.position, VehicleCategory.id)
                )
            ).scalars()
        )
        index = next((n for n, c in enumerate(rows) if c.id == category_id), None)
        if index is None:
            raise NotFoundError("Тип техники не найден")
        other = index - 1 if direction == "up" else index + 1
        if not 0 <= other < len(rows):
            return
        a, b = rows[index], rows[other]
        a.position, b.position = b.position, a.position
        if (
            a.position == b.position
        ):  # позиции совпали из-за ручной правки: разводим, чтобы порядок изменился
            b.position = a.position + (1 if direction == "up" else -1)
        await self._categories_changed()
