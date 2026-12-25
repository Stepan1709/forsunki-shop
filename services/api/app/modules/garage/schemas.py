from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class VehicleEngineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class VehicleIn(BaseModel):
    """Автомобиль: модель из справочника (`vehicle_model_id`) или марка и модель текстом. Двигатель необязателен:
    из справочника (`engine_id`) или текстом."""

    vehicle_model_id: int | None = None
    make: str | None = Field(default=None, min_length=2, max_length=60)
    model: str | None = Field(default=None, min_length=1, max_length=60)
    engine_id: int | None = None
    engine_text: str | None = Field(default=None, max_length=100)

    @field_validator("make", "model", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("engine_text", mode="after")
    @classmethod
    def _blank_is_none(cls, value: str | None) -> str | None:
        value = value.strip() if value else None
        return value or None

    @model_validator(mode="after")
    def _has_model(self) -> "VehicleIn":
        if self.vehicle_model_id is None and not (self.make and self.model):
            raise ValueError("Укажите марку и модель")
        return self


class VehicleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    make: str
    model: str
    vehicle_model_id: int | None = None  # пусто: покупатель вписал свою модель
    engine: VehicleEngineOut | None = (
        None  # двигатель из справочника: по нему работает подбор товаров
    )
    engine_text: str | None = None  # двигатель текстом (вне справочника): подбор не работает
