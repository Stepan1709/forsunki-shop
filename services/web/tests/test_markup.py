"""Разметка schema.org, хлебные крошки, заголовки и описания страниц."""

import json
import re
from typing import Any

import httpx
import pytest

from app.markup import city_of, opening_hours, price_of
from app.shop_profile import ShopInfo
from tests.fake_api import FakeApi


def nodes(page: str) -> dict[str, dict[str, Any]]:
    """Узлы разметки по типу."""
    [raw] = re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)
    data = json.loads(raw)
    assert data["@context"] == "https://schema.org"
    return {n["@type"] if isinstance(n["@type"], str) else n["@type"][0]: n for n in data["@graph"]}


def meta(page: str) -> tuple[str, str]:
    title = re.search(r"<title>(.*?)</title>", page, re.S)
    description = re.search(r'<meta name="description" content="([^"]*)"', page)
    assert title
    assert description
    return title.group(1), description.group(1)


# ------------------------------------------------------------------------------------ разбор текста
def test_opening_hours() -> None:
    [weekdays, saturday] = opening_hours("Пн–Пт: 9:00-19:00, Сб 10.00 до 16.00, Вс выходной")
    assert weekdays["dayOfWeek"] == ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
    assert (weekdays["opens"], weekdays["closes"]) == ("09:00", "19:00")
    assert saturday["dayOfWeek"] == ["Saturday"]
    assert (saturday["opens"], saturday["closes"]) == ("10:00", "16:00")


@pytest.mark.parametrize(
    "text", ["", "по записи", "Пн-Пт 9:00-19:00, обед 13:00-14:00", "Вс-Пн 9:00-10:00"]
)
def test_unclear_hours_are_not_guessed(text: str) -> None:
    assert opening_hours(text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("от 1 500 ₽", {"minPrice": 1500}),
        ("6000 руб.", {"price": 6000}),
        ("от 8\u00a0000", {"minPrice": 8000}),
        ("по договорённости", None),
        ("1 500 - 3 000 ₽", None),
    ],
)
def test_price(text: str, expected: dict[str, int] | None) -> None:
    result = price_of(text)
    if expected is None:
        assert result is None
    else:
        assert result == {"@type": "PriceSpecification", "priceCurrency": "RUB", **expected}


@pytest.mark.parametrize(
    ("address", "city"),
    [
        ("г. Санкт-Петербург, ул. Заводская, 5", "Санкт-Петербург"),
        ("Нижний Новгород, пр. Ленина, 1", "Нижний Новгород"),
        ("ул. Заводская, 5", ""),
        ("", ""),
    ],
)
def test_city(address: str, city: str) -> None:
    assert city_of(ShopInfo(shop_name="x", shop_address=address)) == city


# ------------------------------------------------------------------------------------ страницы
async def test_placeholders_never_get_into_markup(client: httpx.AsyncClient) -> None:
    shop = nodes((await client.get("/")).text)["AutoRepair"]
    assert not {"telephone", "email", "address", "openingHoursSpecification"} & set(shop)


async def test_business_and_services(client: httpx.AsyncClient, api: FakeApi) -> None:
    api.shop.update(
        shop_name="Дизель </script>",
        shop_phone="+7 812 000-11-22",
        shop_address="г. Санкт-Петербург, ул. Заводская, 5",
        shop_hours="Пн-Сб, 9:00-20:00",
    )
    page = (await client.get("/repair")).text
    found = nodes(page)
    shop = found["AutoRepair"]
    assert shop["name"] == "Дизель </script>"  # закрывающий тег не вырвался из разметки
    assert shop["telephone"] == "+7 812 000-11-22"
    assert shop["address"]["addressLocality"] == "Санкт-Петербург"
    assert len(shop["openingHoursSpecification"][0]["dayOfWeek"]) == 6
    offers = found["Service"]["hasOfferCatalog"]["itemListElement"]
    assert [o["itemOffered"]["name"] for o in offers] == [s["title"] for s in api.services]
    assert found["Service"]["provider"]["@id"] == shop["@id"]
    assert "Санкт-Петербург" in meta(page)[0]
    assert "AggregateRating" not in page


async def test_faq_repeats_visible_questions(client: httpx.AsyncClient) -> None:
    page = (await client.get("/about")).text
    questions = nodes(page)["FAQPage"]["mainEntity"]
    assert [q["name"] for q in questions] == ["Как оплатить заказ?", "Ремонтируете ТНВД?"]
    assert all(q["name"] in page.partition("</head>")[2] for q in questions)


async def test_product_page(client: httpx.AsyncClient) -> None:
    page = (await client.get("/shop/bosch-0445110183-1")).text
    item = nodes(page)["Product"]
    assert item["mpn"] == "0 445 110 183"
    assert item["offers"]["price"] == "45000.00"
    assert item["offers"]["availability"].endswith("/InStock")
    assert item["offers"]["itemCondition"].endswith("/NewCondition")
    title, description = meta(page)
    assert title.startswith(
        "Форсунка Bosch 0445110183, купить"
    )  # артикул уже есть, второй раз не нужен
    assert "Цена 45" in description
    assert "OM651" in description
    crumbs = nodes(page)["BreadcrumbList"]["itemListElement"]
    assert [c["name"] for c in crumbs] == ["Главная", "Магазин", "Форсунка Bosch 0445110183"]
    assert '<span aria-current="page">Форсунка Bosch 0445110183</span>' in page


async def test_classes_have_their_own_texts(client: httpx.AsyncClient) -> None:
    injectors = (await client.get("/shop")).text
    pumps = (await client.get("/shop?class=tnvd")).text
    assert meta(injectors) != meta(pumps)
    assert ">ТНВД для дизельных двигателей</h1>" in pumps
    names = [c["name"] for c in nodes(pumps)["BreadcrumbList"]["itemListElement"]]
    assert names == ["Главная", "Магазин", "ТНВД"]


async def test_public_pages_have_unique_texts_and_one_h1(client: httpx.AsyncClient) -> None:
    paths = [
        "/",
        "/shop",
        "/shop?class=tnvd",
        "/shop/bosch-0445110183-1",
        "/repair",
        "/about",
        "/privacy",
    ]
    pages = [(await client.get(p)).text for p in paths]
    texts = [meta(p) for p in pages]
    assert len({t for t, _ in texts}) == len(paths)
    assert len({d for _, d in texts}) == len(paths)
    for path, page in zip(paths, pages, strict=True):
        assert page.count("<h1") == 1, path


async def test_service_pages_have_no_markup(client: httpx.AsyncClient) -> None:
    for path in ("/login", "/privacy", "/shop/9999"):
        assert "ld+json" not in (await client.get(path)).text
