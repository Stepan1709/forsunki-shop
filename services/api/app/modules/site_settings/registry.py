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
