from typing import Literal

from pydantic import BaseModel, Field, field_validator

MoveDirection = Literal["up", "down"]


class ServiceOut(BaseModel):
    id: int
    title: str
    price: str


class ServiceAdminOut(ServiceOut):
    position: int


class ServiceIn(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    price: str = Field(min_length=1, max_length=100)

    @field_validator("title", "price", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class ServiceUpdate(BaseModel):
    """Частичная правка: не переданное поле не меняется."""

    title: str | None = Field(default=None, min_length=2, max_length=200)
    price: str | None = Field(default=None, min_length=1, max_length=100)

    @field_validator("title", "price", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value
