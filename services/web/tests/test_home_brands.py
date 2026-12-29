"""Бренды на главной: из справочника производителей, со ссылками в магазин."""

import re
from pathlib import Path

import httpx
import pytest

from app.assets import STATIC, brand_logo
from tests.fake_api import FakeApi


async def test_brands_lead_to_the_shop(client: httpx.AsyncClient) -> None:
    hero = (await client.get("/")).text.partition("<h1")[2].partition("</section>")[0]
    assert hero.index("Заказать ремонт") < hero.index('href="/shop?manufacturer=bosch"')
    assert 'alt="Denso"' in hero
    assert re.search(r'src="/static/brands/bosch\.webp\?v=[0-9a-f]+"', hero)


async def test_home_opens_without_brands(client: httpx.AsyncClient, api: FakeApi) -> None:
    api.overrides["/catalog/manufacturers"] = lambda call: httpx.Response(503, json={"detail": "x"})
    response = await client.get("/")
    assert response.status_code == 200
    assert 'aria-label="Бренды"' not in response.text


async def test_brand_without_logo_is_shown_by_name(client: httpx.AsyncClient, api: FakeApi) -> None:
    brand = [{"id": 9, "name": "Новый <b>", "slug": "new-one"}]
    api.overrides["/catalog/manufacturers"] = lambda call: httpx.Response(200, json=brand)
    assert ">Новый &lt;b&gt;</a>" in (await client.get("/")).text


@pytest.mark.parametrize("slug", ["../brand/logo", "", "нет", "a/b"])
def test_logo_name_cannot_leave_the_folder(slug: str) -> None:
    assert brand_logo(slug) is None


def test_logos_are_light() -> None:
    logos = list(Path(STATIC, "brands").glob("*.webp"))
    assert {p.stem for p in logos} >= {"bosch", "delphi", "denso", "siemens"}
    assert all(p.stat().st_size < 15_000 for p in logos)
