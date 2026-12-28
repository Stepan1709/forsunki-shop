"""Понятные адреса товаров и перенаправление со старых."""

import httpx
import pytest

from app.product_url import product_id, product_path
from tests.fake_api import FakeApi

URL = "/shop/bosch-0445110183-1"


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        ("0 445 110 183", "/shop/bosch-0445110183-7"),
        ("095000-5550/A", "/shop/bosch-0950005550a-7"),
        ("ТНВД", "/shop/bosch-7"),
    ],
)
def test_path(number: str, expected: str) -> None:
    assert product_path(7, "bosch", number) == expected
    assert product_id(expected.removeprefix("/shop/")) == 7


@pytest.mark.parametrize("address", ["", "bosch", "0", "12a", "-", "99999999999", "x-4294967296"])
def test_not_a_product(address: str) -> None:
    assert product_id(address) is None


@pytest.mark.parametrize("old", ["/shop/1", "/shop/denso-0445110183-1", "/shop/что-то-1"])
async def test_old_and_wrong_addresses_redirect(client: httpx.AsyncClient, old: str) -> None:
    response = await client.get(f"{old}?utm_source=x")
    assert (response.status_code, response.headers["location"]) == (301, f"{URL}?utm_source=x")
    assert (await client.get(URL)).status_code == 200


async def test_shop_links_lead_straight_to_the_product(client: httpx.AsyncClient) -> None:
    assert f'href="{URL}"' in (await client.get("/shop")).text


async def test_redirect_is_not_counted_as_a_view(client: httpx.AsyncClient, api: FakeApi) -> None:
    from app.stats import PRODUCT_PREFIX, today_key

    browser = {"user-agent": "Mozilla/5.0 Chrome/140"}
    await client.get("/shop/1", headers=browser, follow_redirects=True)
    redis = client._transport.app.state.redis  # type: ignore[attr-defined]
    assert await redis.hget(f"{PRODUCT_PREFIX}{today_key()}", "1") == "1"
