from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.modules.catalog.models import InjectorCondition


class ManufacturerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    slug: str


class DictionaryItemOut(BaseModel):
    """Значение справочника (тип форсунки, привод): то, что видит покупатель."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    slug: str


class EngineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


MoveDirection = Literal["up", "down"]


class VehicleCategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class InjectorListItem(BaseModel):
    id: int
    oem_number: str
    title: str
    manufacturer: ManufacturerOut
    product_class: DictionaryItemOut  # класс товара (форсунки, ТНВД...)
    type: DictionaryItemOut
    condition: InjectorCondition
    actuator: DictionaryItemOut | None = None  # привод клапана; None, если не указан
    price_kopecks: int  # цена в копейках (целое число: без ошибок округления)
    cash_price_kopecks: int | None = None  # цена при оплате при получении; None: отдельной цены нет
    stock: int
    is_new: bool = False  # отмечен администратором как новинка
    is_analog: bool = False  # аналог (копия) оригинала; False: оригинал
    analogs_count: int = 0  # сколько товаров связано с этим как аналоги (в обе стороны)
    vehicle_categories: list[VehicleCategoryOut] = Field(default_factory=list)  # типы техники
    image_url: str | None = None  # временная ссылка на картинку, строится при каждом ответе
    image_small_url: str | None = None  # лёгкая копия для плитки; None, пока воркер её не сделал


class InjectorImageOut(BaseModel):
    id: int
    url: str  # временная ссылка, строится при каждом ответе
    small_url: str | None = None  # лёгкие копии (WebP); None, пока воркер их не сделал
    large_url: str | None = None


class InjectorCard(InjectorListItem):
    description: str
    engines: list[EngineOut]
    # Все изображения по порядку показа (первое главное, оно же image_url).
    images: list[InjectorImageOut] = Field(default_factory=list)
    # Связанные товары (активные): сначала оригиналы, затем аналоги. Страница карточки делит их на «Оригинал» и «Аналоги».
    analogs: list[InjectorListItem] = Field(default_factory=list)


class InjectorPage(BaseModel):
    items: list[InjectorListItem]
    # Непрозрачный курсор следующей страницы; None, если страница последняя.
    next_cursor: str | None = None


# ----------------------------------------------------------------------------------- администратор
class InjectorAdminItem(InjectorListItem):
    is_active: bool


class InjectorAdminCard(InjectorCard):
    is_active: bool


class InjectorAdminPage(BaseModel):
    items: list[InjectorAdminItem]
    next_cursor: str | None = None


class ImageOrderIn(BaseModel):
    """Новый порядок изображений: id ровно тех, что есть у товара, в нужной последовательности."""

    image_ids: list[int] = Field(max_length=50)


class InjectorCreate(BaseModel):
    oem_number: str = Field(min_length=3, max_length=64)
    title: str = Field(min_length=2, max_length=200)
    description: str = Field(default="", max_length=5000)
    manufacturer_id: int
    class_id: int  # класс товара; после создания не меняется
    type_id: int
    condition: InjectorCondition
    actuator_id: int | None = None
    price_kopecks: int = Field(ge=0, le=100_000_000)
    cash_price_kopecks: int | None = Field(default=None, ge=0, le=100_000_000)
    stock: int = Field(ge=0, le=100_000)
    is_active: bool = True
    is_new: bool = False
    is_analog: bool = False
    vehicle_category_ids: list[int] = Field(default_factory=list, max_length=20)
    # Двигатели названиями: отсутствующие создаются, существующие переиспользуются.
    engines: list[str] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def _cash_price_not_above_regular(self) -> "InjectorCreate":
        if self.cash_price_kopecks is not None and self.cash_price_kopecks > self.price_kopecks:
            raise ValueError("Цена при получении не может быть выше обычной")
        return self


class InjectorUpdate(BaseModel):
    """Частичное изменение: меняются только присланные поля."""

    oem_number: str | None = Field(default=None, min_length=3, max_length=64)
    title: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    manufacturer_id: int | None = None
    type_id: int | None = None
    condition: InjectorCondition | None = None
    actuator_id: int | None = None  # присланный null очищает признак
    price_kopecks: int | None = Field(default=None, ge=0, le=100_000_000)
    cash_price_kopecks: int | None = Field(default=None, ge=0, le=100_000_000)  # null очищает
    stock: int | None = Field(default=None, ge=0, le=100_000)
    is_active: bool | None = None
    is_analog: bool | None = None
    # None: не менять; [] убирает все типы техники.
    vehicle_category_ids: list[int] | None = Field(default=None, max_length=20)
    is_new: bool | None = (
        None  # True отмечает новинкой (если ещё не отмечен), False снимает отметку
    )
    engines: list[str] | None = Field(default=None, max_length=50)


# ----------------------------------------------------------------------------------- типы техники (админ)
class VehicleCategoryAdminOut(VehicleCategoryOut):
    position: int
    injectors_count: int  # сколько форсунок отнесено к типу (видно перед удалением)


class VehicleCategoryIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)


# ----------------------------------------------------------------------------------- справочники (админ)
class DictionaryAdminOut(BaseModel):
    """Значение справочника для страницы «Расширение»: с числом товаров, которые его используют."""

    id: int
    name: str
    slug: str
    position: int | None = None  # у справочников без ручного порядка (производители) пусто
    injectors_count: int


class DictionaryIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    # Класс товаров: обязателен для типов и приводов (у каждого класса свои), у производителей привязывает к классу.
    class_id: int | None = None


class AnalogLinkOut(BaseModel):
    """Связанный товар для редактирования аналогов в админке (видны и скрытые товары)."""

    id: int
    oem_number: str
    title: str
    manufacturer: ManufacturerOut
    is_analog: bool
    is_active: bool


class SitemapItem(BaseModel):
    """Всё, из чего сайт строит адрес страницы товара, и дата изменения."""

    id: int
    oem_number: str
    manufacturer_slug: str
    updated_at: datetime
