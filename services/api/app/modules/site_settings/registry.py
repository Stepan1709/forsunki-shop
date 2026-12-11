"""Перечень настроек сайта. Новая настройка добавляется одной записью здесь (и строкой в миграции, если её значение по
умолчанию должно отличаться от кода). Неизвестный ключ API не принимает: опечатка не создаст «мусорную» настройку."""

from dataclasses import dataclass

ONLINE_PAYMENT = "online_payment_enabled"
CASH_PAYMENT = "cash_payment_enabled"


@dataclass(frozen=True)
class SettingDef:
    title: str
    description: str
    default: bool


SETTINGS: dict[str, SettingDef] = {
    ONLINE_PAYMENT: SettingDef(
        title="Оплата картой онлайн",
        description=(
            "Покупатель может выбрать оплату на сайте. Пока касса не подключена, держите выключенной: "
            "уже оформленные онлайн-заказы всё равно можно оплатить."
        ),
        default=False,
    ),
    CASH_PAYMENT: SettingDef(
        title="Оплата при получении",
        description="Покупатель может выбрать оплату наличными или переводом при получении заказа.",
        default=True,
    ),
}


# Текстовые данные сайта: ключ -> (подпись, значение по умолчанию, максимальная длина). Значения по умолчанию совпадают
# с прежними настройками сайта (SHOP_* в web/app/config.py), поэтому до первой правки в админке ничего не меняется.
SHOP_FIELDS: dict[str, tuple[str, str, int]] = {
    "shop_name": ("Название сайта", "Forsunki", 40),
    "shop_phone": ("Телефон", "+7 000 000-00-00", 32),
    "shop_email": ("Почта", "repair@forsunki.local", 254),
    "shop_address": ("Адрес сервиса", "г. Москва, ул. Примерная, 1 (мастерская)", 200),
    "shop_hours": ("Часы работы", "Пн-Сб, 9:00-19:00", 100),
    "owner_name": ("Владелец сайта (ФИО или название ИП)", "", 150),
    "owner_tax_id": ("ИНН или ОГРНИП", "", 30),
}
