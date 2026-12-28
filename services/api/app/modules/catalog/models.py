import enum
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    false,
    func,
    or_,
    select,
    text,
    true,
)
from sqlalchemy.orm import Mapped, column_property, mapped_column, relationship

from app.core.db import Base


class InjectorCondition(enum.StrEnum):
    NEW = "new"
    REMANUFACTURED = "remanufactured"  # восстановленная


def _enum(enum_cls: type[enum.StrEnum], name: str) -> Enum:
    # values_callable: в БД хранятся значения ('common_rail'), а не имена ('COMMON_RAIL').
    return Enum(enum_cls, name=name, values_callable=lambda e: [m.value for m in e])


# Связь «многие ко многим»: одна форсунка подходит к нескольким двигателям и наоборот.
# Составной первичный ключ не даёт записать одну и ту же пару дважды.
injector_engines = Table(
    "injector_engines",
    Base.metadata,
    Column("injector_id", ForeignKey("injectors.id", ondelete="CASCADE"), primary_key=True),
    Column("engine_id", ForeignKey("engines.id", ondelete="CASCADE"), primary_key=True),
    # Обратный поиск «какие форсунки подходят к двигателю X» идёт по engine_id.
    Index("ix_injector_engines_engine_id", "engine_id"),
)


# Аналоги: симметричная связь «этот товар это аналог (копия) того». Каждая пара хранится ОДИН раз в порядке
# injector_id < analog_id (CHECK ниже), поэтому дубля «A-B» и «B-A» быть не может; искать нужно в обе стороны.
# Транзитивность не выводится: A≈B и B≈C не значит A≈C, администратор задаёт пары явно.
injector_analogs = Table(
    "injector_analogs",
    Base.metadata,
    Column("injector_id", ForeignKey("injectors.id", ondelete="CASCADE"), primary_key=True),
    Column("analog_id", ForeignKey("injectors.id", ondelete="CASCADE"), primary_key=True),
    CheckConstraint("injector_id < analog_id", name="analog_pair_ordered"),
    Index("ix_injector_analogs_analog_id", "analog_id"),
)


class InjectorImage(Base):
    """Изображение товара. Порядок задаёт position (0 это главное); читать всегда `ORDER BY position, id`.

    Уникальности по (injector_id, position) нет намеренно: при перестановке она мешала бы записывать позиции
    по одной. Целостность обеспечивает сервис: он меняет все позиции товара в одной транзакции под блокировкой строки.
    """

    __tablename__ = "injector_images"

    id: Mapped[int] = mapped_column(primary_key=True)
    injector_id: Mapped[int] = mapped_column(ForeignKey("injectors.id", ondelete="CASCADE"))
    image_key: Mapped[str] = mapped_column(String(255), unique=True)  # ключ объекта в S3
    # Есть ли лёгкие копии для сайта; NULL: воркер ещё не обработал (см. worker/image_variants.py).
    has_variants: Mapped[bool | None] = mapped_column(default=None)
    position: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("position >= 0", name="position_non_negative"),
        Index("ix_injector_images_injector_position", "injector_id", "position"),
        Index("ix_injector_images_pending_variants", "id", postgresql_where="has_variants IS NULL"),
    )


# Связь «многие ко многим»: у форсунки может быть несколько типов техники (подходит и легковым, и лёгким
# коммерческим), а к типу относится много форсунок.
injector_vehicle_categories = Table(
    "injector_vehicle_categories",
    Base.metadata,
    Column("injector_id", ForeignKey("injectors.id", ondelete="CASCADE"), primary_key=True),
    Column(
        "category_id", ForeignKey("vehicle_categories.id", ondelete="CASCADE"), primary_key=True
    ),
    # Фильтр «форсунки этого типа техники» идёт по category_id.
    Index("ix_injector_vehicle_categories_category_id", "category_id"),
)


class VehicleCategory(Base):
    """Тип техники, к которой относится форсунка (легковые, грузовые, спецтехника...). Список ведёт администратор."""

    __tablename__ = "vehicle_categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    # Порядок показа в фильтре и форме: по возрастанию; новый тип получает максимум + 1.
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    def __str__(self) -> str:
        return self.name


class ProductClass(Base):
    """Класс товаров (форсунки, ТНВД...). У каждого класса свои типы и приводы, а производители привязаны к
    классам связью «многие ко многим». Список ведёт администратор на странице «Расширение»."""

    __tablename__ = "product_classes"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    # Стабильное имя для адресов (`/shop?class=tnvd`); при переименовании не меняется.
    slug: Mapped[str] = mapped_column(String(100), unique=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    def __str__(self) -> str:
        return self.name


# Какие производители относятся к классу. Один Bosch может быть и в форсунках, и в ТНВД: связь, а не копия записи.
class_manufacturers = Table(
    "class_manufacturers",
    Base.metadata,
    Column("class_id", ForeignKey("product_classes.id", ondelete="CASCADE"), primary_key=True),
    Column("manufacturer_id", ForeignKey("manufacturers.id", ondelete="CASCADE"), primary_key=True),
    Index("ix_class_manufacturers_manufacturer_id", "manufacturer_id"),
)


class InjectorType(Base):
    """Тип товара внутри класса (Common Rail, насос-форсунка...; у ТНВД свои типы). Название и slug уникальны
    в пределах класса. Список ведёт администратор на странице «Расширение»."""

    __tablename__ = "injector_types"

    id: Mapped[int] = mapped_column(primary_key=True)
    class_id: Mapped[int] = mapped_column(ForeignKey("product_classes.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(100))
    # Стабильное имя для адресов и фильтра (`?type=common_rail`); при переименовании не меняется.
    slug: Mapped[str] = mapped_column(String(100))
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("class_id", "name", name="uq_injector_types_class_name"),
        UniqueConstraint("class_id", "slug", name="uq_injector_types_class_slug"),
    )

    def __str__(self) -> str:
        return self.name


class InjectorActuator(Base):
    """Привод клапана (электромагнитный, пьезо...). Отдельный признак от типа: бывает и у Common Rail, и у
    насос-форсунок. Список ведёт администратор."""

    __tablename__ = "injector_actuators"

    id: Mapped[int] = mapped_column(primary_key=True)
    class_id: Mapped[int] = mapped_column(ForeignKey("product_classes.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(100))
    slug: Mapped[str] = mapped_column(String(100))
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("class_id", "name", name="uq_injector_actuators_class_name"),
        UniqueConstraint("class_id", "slug", name="uq_injector_actuators_class_slug"),
    )

    def __str__(self) -> str:
        return self.name


class Manufacturer(Base):
    __tablename__ = "manufacturers"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    slug: Mapped[str] = mapped_column(String(100), unique=True)  # для URL и фильтра: "bosch"

    def __str__(self) -> str:  # так запись называется в выпадающих списках админки
        return self.name


class Engine(Base):
    __tablename__ = "engines"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Полное название для поиска пользователем: "Mercedes-Benz OM651 2.1 CDI".
    name: Mapped[str] = mapped_column(String(200), unique=True)

    # Ниже данные базы знаний по технике (modules/vehicles). У двигателя, вписанного администратором в форму товара,
    # они пустые; заполненный key значит, что запись пришла из файла данных и обновляется загрузкой.
    key: Mapped[str | None] = mapped_column(String(100), unique=True, default=None)
    brand: Mapped[str | None] = mapped_column(String(60), default=None)
    code: Mapped[str | None] = mapped_column(String(60), default=None)
    variant: Mapped[str | None] = mapped_column(String(300), default=None)
    # Текстом: у семейств бывает несколько значений («4.8|7.2», «136|170|204»).
    displacement: Mapped[str | None] = mapped_column(String(20), default=None)
    power_hp: Mapped[str | None] = mapped_column(String(60), default=None)
    fuel_system: Mapped[str | None] = mapped_column(String(60), default=None)
    system_maker: Mapped[str | None] = mapped_column(String(60), default=None)
    year_from: Mapped[int | None] = mapped_column(Integer, default=None)
    year_to: Mapped[int | None] = mapped_column(Integer, default=None)
    aliases: Mapped[str | None] = mapped_column(String(300), default=None)
    source_url: Mapped[str | None] = mapped_column(String(500), default=None)

    __table_args__ = (
        # Триграммный индекс ускоряет поиск подстроки (ILIKE '%om651%'), который обычный B-tree не умеет.
        Index(
            "ix_engines_name_trgm",
            "name",
            postgresql_using="gin",
            postgresql_ops={"name": "gin_trgm_ops"},
        ),
    )

    def __str__(self) -> str:
        return self.name


class Injector(Base):
    __tablename__ = "injectors"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Артикул как его пишут люди: "0 445 110 183". Показываем его.
    oem_number: Mapped[str] = mapped_column(String(64))
    # Тот же артикул без пробелов/дефисов в верхнем регистре: "0445110183". По нему ищем, чтобы запрос
    # "0445-110 183" находил товар. Заполняется в сервисе при сохранении (см. normalize_oem).
    oem_normalized: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    manufacturer_id: Mapped[int] = mapped_column(
        ForeignKey("manufacturers.id", ondelete="RESTRICT")
    )
    # Класс товара (форсунки, ТНВД...). Таблицу и адреса `injectors` не переименовываем: на них завязаны заказы.
    class_id: Mapped[int] = mapped_column(ForeignKey("product_classes.id", ondelete="RESTRICT"))
    # RESTRICT: тип и привод, которые используются, удалить нельзя (сначала их меняют у товаров).
    type_id: Mapped[int] = mapped_column(ForeignKey("injector_types.id", ondelete="RESTRICT"))
    condition: Mapped[InjectorCondition] = mapped_column(
        _enum(InjectorCondition, "injector_condition")
    )
    # Необязательный признак: у товаров, добавленных до его появления, он пуст и показывается только когда задан.
    actuator_id: Mapped[int | None] = mapped_column(
        ForeignKey("injector_actuators.id", ondelete="RESTRICT"), default=None
    )
    # Деньги только целыми копейками: float даёт ошибки округления (0.1 + 0.2 != 0.3).
    price_kopecks: Mapped[int] = mapped_column(Integer)
    # Цена при оплате при получении (наличными или переводом): ниже обычной, потому что нет комиссии эквайринга.
    # NULL: отдельной цены нет, при любом способе оплаты платят обычную. Администратор вводит обе цены вручную.
    cash_price_kopecks: Mapped[int | None] = mapped_column(Integer, default=None)
    stock: Mapped[int] = mapped_column(Integer, default=0)
    # Признак происхождения: оригинал (False) или аналог, копия оригинала (True). По нему карточка аналога показывает
    # кнопку «Посмотреть оригинал». Связь между товарами хранится в injector_analogs.
    is_analog: Mapped[bool] = mapped_column(default=False, server_default=false())
    is_active: Mapped[bool] = mapped_column(default=True, server_default=true())
    # Когда админ отметил товар как новинку; NULL значит «не новинка». Время нужно для порядка в блоке «Новинки»:
    # недавно отмеченные идут первыми.
    new_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Сколько аналогов связано с товаром (в обе стороны): по нему список магазина решает, показывать ли «Аналоги».
    analogs_count: Mapped[int] = column_property(
        select(func.count())
        .select_from(injector_analogs)
        .where(or_(injector_analogs.c.injector_id == id, injector_analogs.c.analog_id == id))
        .correlate_except(injector_analogs)
        .scalar_subquery()
    )

    manufacturer: Mapped[Manufacturer] = relationship(lazy="joined")
    product_class: Mapped[ProductClass] = relationship(lazy="joined")
    type: Mapped[InjectorType] = relationship(lazy="joined")
    actuator: Mapped[InjectorActuator | None] = relationship(lazy="joined")
    # Изображения по порядку показа; первое главное (его видно в списке магазина). Тоже selectin, как engines.
    images: Mapped[list["InjectorImage"]] = relationship(
        lazy="selectin",
        order_by="(InjectorImage.position, InjectorImage.id)",
        cascade="all, delete-orphan",
    )
    # Типы техники по порядку списка; тоже selectin, как engines и images.
    vehicle_categories: Mapped[list[VehicleCategory]] = relationship(
        secondary=injector_vehicle_categories,
        lazy="selectin",
        order_by="(VehicleCategory.position, VehicleCategory.id)",
    )
    # selectin: одним дополнительным запросом на всю страницу, а не по запросу на каждую форсунку (N+1).
    engines: Mapped[list[Engine]] = relationship(
        secondary=injector_engines, lazy="selectin", order_by=Engine.name
    )

    __table_args__ = (
        # Один и тот же артикул может быть и новым, и восстановленным: это разные товары.
        UniqueConstraint("oem_normalized", "condition", name="uq_injectors_oem_condition"),
        # Защита на уровне БД: даже ошибка в коде не запишет отрицательный остаток или цену.
        CheckConstraint("stock >= 0", name="stock_non_negative"),
        CheckConstraint("price_kopecks >= 0", name="price_non_negative"),
        # Цена за наличные не выше обычной: иначе «скидка» работала бы наоборот.
        CheckConstraint(
            "cash_price_kopecks IS NULL OR (cash_price_kopecks >= 0 AND cash_price_kopecks <= price_kopecks)",
            name="cash_price_valid",
        ),
        Index("ix_injectors_manufacturer_id", "manufacturer_id"),
        Index("ix_injectors_class_id", "class_id"),
        Index("ix_injectors_type_id", "type_id"),
        Index("ix_injectors_condition", "condition"),
        Index("ix_injectors_actuator_id", "actuator_id"),
        # Частичный индекс: новинок единицы, обычный индекс по всем товарам был бы почти весь пустым (NULL).
        Index(
            "ix_injectors_new_at",
            text("new_at DESC"),
            postgresql_where=text("new_at IS NOT NULL"),
        ),
        Index(
            "ix_injectors_oem_normalized_trgm",
            "oem_normalized",
            postgresql_using="gin",
            postgresql_ops={"oem_normalized": "gin_trgm_ops"},
        ),
    )

    def __str__(self) -> str:
        return f"{self.oem_number} ({self.title})"
