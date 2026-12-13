from datetime import datetime

from pydantic import BaseModel, EmailStr, Field, TypeAdapter, field_validator


class PublicSettings(BaseModel):
    """Что нужно покупателю: какие способы оплаты сейчас доступны."""

    online_payment_enabled: bool
    cash_payment_enabled: bool


class SettingOut(BaseModel):
    key: str
    title: str
    description: str
    value: bool
    updated_at: datetime | None  # пусто, пока настройку никто не менял
    updated_by_email: str | None


class SettingUpdate(BaseModel):
    value: bool


class ShopProfile(BaseModel):
    """Данные сайта для посетителей: шапка, подвал, страницы «О нас» и «Ремонт», письма."""

    shop_name: str
    shop_phone: str
    shop_email: str
    shop_address: str
    shop_hours: str
    owner_name: str
    owner_tax_id: str
    # Тексты главной страницы, подвала и описания (см. HOME_FIELDS в registry.py).
    home_title: str
    home_subtitle: str
    home_benefit1_title: str
    home_benefit1_text: str
    home_benefit2_title: str
    home_benefit2_text: str
    home_benefit3_title: str
    home_benefit3_text: str
    home_cta_title: str
    home_cta_text: str
    home_cta_button: str
    footer_tagline: str
    seo_title: str
    seo_description: str


class ShopProfileAdminOut(ShopProfile):
    updated_at: datetime | None  # пусто, пока данные никто не менял
    updated_by_email: str | None


_EMAIL = TypeAdapter(EmailStr)


class ShopProfileIn(BaseModel):
    """Изменение данных сайта. Название обязательно; остальное можно очистить (пустое поле в подвале не показывается)."""

    shop_name: str = Field(min_length=1, max_length=40)
    shop_phone: str = Field(default="", max_length=32)
    shop_email: str = Field(default="", max_length=254)
    shop_address: str = Field(default="", max_length=200)
    shop_hours: str = Field(default="", max_length=100)
    owner_name: str = Field(default="", max_length=150)
    owner_tax_id: str = Field(default="", max_length=30)

    @field_validator("*", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("shop_name")
    @classmethod
    def _name_not_blank(cls, value: str) -> str:
        if not value:
            raise ValueError("Название сайта не может быть пустым")
        return value

    @field_validator("shop_email")
    @classmethod
    def _email_format(cls, value: str) -> str:
        if value:
            _EMAIL.validate_python(value)
        return value


class HomeTextsIn(BaseModel):
    """Изменение текстов главной страницы. Пустое поле означает «вернуть текст по умолчанию»."""

    home_title: str = Field(default="", max_length=160)
    home_subtitle: str = Field(default="", max_length=500)
    home_benefit1_title: str = Field(default="", max_length=60)
    home_benefit1_text: str = Field(default="", max_length=300)
    home_benefit2_title: str = Field(default="", max_length=60)
    home_benefit2_text: str = Field(default="", max_length=300)
    home_benefit3_title: str = Field(default="", max_length=60)
    home_benefit3_text: str = Field(default="", max_length=300)
    home_cta_title: str = Field(default="", max_length=120)
    home_cta_text: str = Field(default="", max_length=300)
    home_cta_button: str = Field(default="", max_length=40)
    footer_tagline: str = Field(default="", max_length=120)
    seo_title: str = Field(default="", max_length=80)
    seo_description: str = Field(default="", max_length=300)

    @field_validator("*", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value
