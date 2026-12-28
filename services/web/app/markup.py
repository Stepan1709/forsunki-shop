"""Разметка schema.org (JSON-LD): кто мы, услуги с ценами, товары, вопросы и ответы, хлебные крошки.

По ней поисковики и нейросети понимают страницу без догадок. Правило одно: в разметке только то, что видно на странице и
правда. Поэтому заглушки из настроек (телефон из нулей, «ул. Примерная») в неё не попадают, а рейтинга и отзывов нет,
пока нет настоящих.
"""

import re
from dataclasses import dataclass
from typing import Any

from app.config import Settings
from app.product_url import product_url
from app.shop_profile import ShopInfo

Json = dict[str, Any]


@dataclass(frozen=True)
class Crumb:
    title: str
    href: str


HOME = Crumb("Главная", "/")
SHOP = Crumb("Магазин", "/shop")

_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_DAY_INDEX = {name: i for i, name in enumerate(["пн", "вт", "ср", "чт", "пт", "сб", "вс"])}
_HOURS = re.compile(
    r"(?P<first>пн|вт|ср|чт|пт|сб|вс)(?:\s*[-–—]\s*(?P<last>пн|вт|ср|чт|пт|сб|вс))?[\s,:]*(?:с\s*)?"
    r"(?P<open>\d{1,2}[:.]\d{2})\s*(?:[-–—]|до)\s*(?P<close>\d{1,2}[:.]\d{2})",
    re.IGNORECASE,
)


def real(shop: ShopInfo, field: str) -> str:
    """Значение из «Данных сайта» или пустая строка, если там ещё заглушка."""
    value = str(getattr(shop, field)).strip()
    return "" if value == Settings.model_fields[field].default else value


def city_of(shop: ShopInfo) -> str:
    """Город из адреса вида «г. Санкт-Петербург, ул. …» или «Санкт-Петербург, …»."""
    first = real(shop, "shop_address").split(",")[0].strip()
    found = re.match(
        r"^(?:г\.?\s*|город\s+)?([А-ЯЁ][а-яё]+(?:-[А-ЯЁа-яё]+| [А-ЯЁ][а-яё]+)*)$", first
    )
    return found.group(1) if found else ""


def opening_hours(text: str) -> list[Json]:
    """«Пн-Пт 9:00-19:00, Сб 10:00-16:00» -> часы по дням. Непонятный текст даёт пустой список, а не догадку."""
    rest = _HOURS.sub("", text)
    if re.search(r"[^\s,;.]", re.sub(r"(вс|сб)[\s,:-]*(выходной|закрыто)", "", rest, flags=re.I)):
        return []
    result = []
    for match in _HOURS.finditer(text):
        first = _DAY_INDEX[match["first"].lower()]
        last = _DAY_INDEX[(match["last"] or match["first"]).lower()]
        if last < first:
            return []
        opens, closes = (match[k].replace(".", ":").zfill(5) for k in ("open", "close"))
        result.append(
            {
                "@type": "OpeningHoursSpecification",
                "dayOfWeek": _DAYS[first : last + 1],
                "opens": opens,
                "closes": closes,
            }
        )
    return result


def _site(settings: Settings) -> str:
    return settings.site_url.rstrip("/")


def _clean(data: Json) -> Json:
    return {k: v for k, v in data.items() if v not in ("", None, [], {})}


def business(shop: ShopInfo, settings: Settings) -> Json:
    site = _site(settings)
    address = real(shop, "shop_address")
    return _clean(
        {
            "@type": ["AutoRepair", "AutoPartsStore"],
            "@id": f"{site}/#business",
            "name": shop.shop_name,
            "description": shop.seo_description,
            "url": f"{site}/",
            "logo": f"{site}/static/brand/logo-256.png",
            "image": f"{site}/static/brand/og-image.png",
            "telephone": real(shop, "shop_phone"),
            "email": real(shop, "shop_email"),
            "address": _clean(
                {
                    "@type": "PostalAddress",
                    "addressCountry": "RU",
                    "addressLocality": city_of(shop),
                    "streetAddress": address,
                }
            )
            if address
            else None,
            "openingHoursSpecification": opening_hours(real(shop, "shop_hours")),
        }
    )


def website(shop: ShopInfo, settings: Settings) -> Json:
    site = _site(settings)
    return {
        "@type": "WebSite",
        "@id": f"{site}/#website",
        "name": shop.shop_name,
        "url": f"{site}/",
        "inLanguage": "ru",
        "publisher": {"@id": f"{site}/#business"},
    }


def price_of(text: str) -> Json | None:
    """«от 1 500 ₽» -> нижняя граница, «1 500 ₽» -> цена. «По договорённости» цены не даёт."""
    found = re.fullmatch(
        r"(от\s*)?(\d[\d\s\u00a0]*)\s*(?:₽|руб\.?|р\.?)?", text.strip(), re.IGNORECASE
    )
    if found is None:
        return None
    amount = int(re.sub(r"\D", "", found.group(2)))
    return {
        "@type": "PriceSpecification",
        "minPrice" if found.group(1) else "price": amount,
        "priceCurrency": "RUB",
    }


def repair_service(services: list[Json], shop: ShopInfo, settings: Settings) -> Json:
    site = _site(settings)
    return _clean(
        {
            "@type": "Service",
            "@id": f"{site}/repair#service",
            "name": "Ремонт дизельных форсунок и ТНВД",
            "serviceType": "Ремонт топливной аппаратуры дизельных двигателей",
            "url": f"{site}/repair",
            "provider": {"@id": f"{site}/#business"},
            "areaServed": city_of(shop),
            "hasOfferCatalog": {
                "@type": "OfferCatalog",
                "name": "Услуги и цены",
                "itemListElement": [
                    _clean(
                        {
                            "@type": "Offer",
                            "itemOffered": {"@type": "Service", "name": s["title"]},
                            "priceSpecification": price_of(s["price"]),
                        }
                    )
                    for s in services
                ],
            }
            if services
            else None,
        }
    )


def faq_page(faq: list[Json], settings: Settings) -> Json:
    return {
        "@type": "FAQPage",
        "@id": f"{_site(settings)}/about#faq",
        "mainEntity": [
            {
                "@type": "Question",
                "name": item["question"],
                "acceptedAnswer": {"@type": "Answer", "text": item["answer"]},
            }
            for item in faq
        ],
    }


def product(item: Json, settings: Settings) -> Json:
    site = _site(settings)
    url = site + product_url(item)
    condition = "NewCondition" if item["condition"] == "new" else "RefurbishedCondition"
    return _clean(
        {
            "@type": "Product",
            "@id": f"{url}#product",
            "name": item["title"],
            "url": url,
            "sku": str(item["id"]),
            "mpn": item["oem_number"],
            "brand": {"@type": "Brand", "name": item["manufacturer"]["name"]},
            "category": item["product_class"]["name"],
            "description": " ".join(str(item.get("description") or "").split()),
            "image": [i["url"] for i in item.get("images", [])],
            "offers": {
                "@type": "Offer",
                "url": url,
                "price": f"{item['price_kopecks'] / 100:.2f}",
                "priceCurrency": "RUB",
                "availability": "https://schema.org/"
                + ("InStock" if item["stock"] > 0 else "OutOfStock"),
                "itemCondition": f"https://schema.org/{condition}",
                "seller": {"@id": f"{site}/#business"},
            },
        }
    )


def breadcrumbs(crumbs: list[Crumb], settings: Settings) -> Json:
    site = _site(settings)
    return {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": n, "name": c.title, "item": site + c.href}
            for n, c in enumerate(crumbs, start=1)
        ],
    }


def graph(nodes: list[Json]) -> Json:
    return {"@context": "https://schema.org", "@graph": nodes}
