from pydantic import BaseModel, ConfigDict


class MakeOut(BaseModel):
    name: str
    search: str  # все написания, по которым марку ищут в списке: «bmw бмв бэха»


class VehicleModelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str  # модель с поколением: «Sprinter 906»
    search: str  # то же с русскими написаниями: «sprinter 906 спринтер»
    year_from: int | None
    year_to: int | None


class ModelEngineOut(BaseModel):
    id: int
    name: str
    trade_names: list[str]  # как двигатель назывался на машине: «220 CDI»


class CrossNumberOut(BaseModel):
    brand: str
    number: str


class PartProductOut(BaseModel):
    """Товар магазина с тем же номером."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    condition: str
    price_kopecks: int
    stock: int


class EnginePartOut(BaseModel):
    kind: str
    manufacturer: str
    part_number: str
    other_numbers: list[str]  # другие номера той же детали
    fits_note: str | None  # для каких машин и вариантов деталь указана в каталоге
    for_model: bool  # в примечании названа модель покупателя
    is_original: bool
    replaced_by: str | None
    for_part: str | None  # распылитель или клапан: для какой форсунки
    oe_numbers: list[CrossNumberOut]
    products: list[PartProductOut]


class EnginePartsOut(BaseModel):
    engine_id: int
    engine_name: str
    # На двигатель ставили разные форсунки, и однозначно выбрать нельзя: покупателю надо сверить номер на своей.
    several_injectors: bool
    parts: list[EnginePartOut]


class KnownNumberOut(BaseModel):
    """Номер есть в справочнике (сам по себе или как номер автопроизводителя)."""

    kind: str
    manufacturer: str
    part_numbers: list[str]  # несколько, если это обозначения деталей для одних и тех же двигателей
    engines: list[str]
