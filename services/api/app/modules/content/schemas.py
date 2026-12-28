from typing import Literal

from pydantic import BaseModel, Field


class PageOut(BaseModel):
    slug: str
    title: str
    body: str


class FaqOut(BaseModel):
    id: int
    question: str
    answer: str


class PhotoOut(BaseModel):
    id: int
    url: str
    small_url: str | None = None  # лёгкие копии (WebP); None, пока воркер их не сделал
    large_url: str | None = None
    caption: str


class AboutOut(BaseModel):
    """Всё, что нужно странице «О нас», одним ответом."""

    shop: PageOut
    repair: PageOut
    faq: list[FaqOut]
    photos: list[PhotoOut]  # фото мастерской по порядку показа


# ----------------------------------------------------------------------------------- администратор
class FaqAdminOut(FaqOut):
    position: int
    is_active: bool


class AboutAdminOut(BaseModel):
    pages: list[PageOut]
    faq: list[FaqAdminOut]  # и скрытые вопросы тоже
    photos: list[PhotoOut]
    photos_max: int


class PageUpdate(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    body: str = Field(min_length=1, max_length=10_000)


class FaqCreate(BaseModel):
    question: str = Field(min_length=3, max_length=300)
    answer: str = Field(min_length=1, max_length=5_000)
    is_active: bool = True


class FaqUpdate(BaseModel):
    """Частичное изменение: меняются только присланные поля."""

    question: str | None = Field(default=None, min_length=3, max_length=300)
    answer: str | None = Field(default=None, min_length=1, max_length=5_000)
    is_active: bool | None = None


class PhotoUpdate(BaseModel):
    caption: str = Field(max_length=200)  # пустая строка убирает подпись


MoveDirection = Literal["up", "down"]
