"""Бренды на главной: из справочника производителей, со ссылками в магазин."""

import httpx

from tests.fake_api import FakeApi


async def test_brands_lead_to_the_shop(client: httpx.AsyncClient) -> None:
    hero = (await client.get("/")).text.partition("<h1")[2].partition("</section>")[0]
    assert hero.index("Заказать ремонт") < hero.index('href="/shop?manufacturer=bosch"')
    assert ">Denso</a>" in hero


async def test_home_opens_without_brands(client: httpx.AsyncClient, api: FakeApi) -> None:
    api.overrides["/catalog/manufacturers"] = lambda call: httpx.Response(503, json={"detail": "x"})
    response = await client.get("/")
    assert response.status_code == 200
    assert 'aria-label="Бренды"' not in response.text
