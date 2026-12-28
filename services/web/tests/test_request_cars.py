"""Автомобили из профиля в заявках на ремонт и на товар."""

import re

import httpx
import pytest

from tests.conftest import csrf_of
from tests.fake_api import FakeApi

BMW = {"id": 1, "make": "BMW", "model": "X5", "engine": {"id": 2, "name": "BMW N57 3.0d"}}
VITO = {"id": 2, "make": "Mercedes-Benz", "model": "Vito", "engine": None, "engine_text": "OM651"}
BMW_TEXT = "BMW X5 (BMW N57 3.0d)"
VITO_TEXT = "Mercedes-Benz Vito (OM651)"
FORMS = pytest.mark.parametrize("path", ["/repair", "/request-part"])


def vehicle(page: str) -> str:
    found = re.search(r'<input id="vehicle"[^>]* value="([^"]*)"', page)
    assert found
    return found.group(1)


def buttons(page: str) -> list[str]:
    return re.findall(r"@click=\"\$refs\.vehicle[^>]+>([^<]+)</button>", page)


@FORMS
async def test_only_car_is_filled_in(buyer: httpx.AsyncClient, api: FakeApi, path: str) -> None:
    api.garage = [BMW]
    page = (await buyer.get(path)).text
    assert vehicle(page) == BMW_TEXT
    assert buttons(page) == []  # выбирать не из чего


@FORMS
async def test_several_cars_are_offered(buyer: httpx.AsyncClient, api: FakeApi, path: str) -> None:
    api.garage = [BMW, VITO]
    page = (await buyer.get(path)).text
    assert vehicle(page) == ""  # какая машина, решает человек
    assert buttons(page) == [BMW_TEXT, VITO_TEXT]

    token = csrf_of(page)
    await buyer.post("/profile/cars/select", data={"csrf_token": token, "car_id": "2"})
    page = (await buyer.get(path)).text
    assert vehicle(page) == VITO_TEXT  # выбранная для подбора
    assert len(buttons(page)) == 2


@FORMS
async def test_error_keeps_what_was_typed(
    buyer: httpx.AsyncClient, api: FakeApi, path: str
) -> None:
    api.garage = [BMW, VITO]
    token = csrf_of((await buyer.get(path)).text)
    response = await buyer.post(path, data={"csrf_token": token, "vehicle": "Своя <машина>"})
    assert response.status_code == 422
    assert vehicle(response.text) == "Своя &lt;машина&gt;"
    assert len(buttons(response.text)) == 2


@FORMS
async def test_guest_and_broken_garage(client: httpx.AsyncClient, api: FakeApi, path: str) -> None:
    api.garage = [BMW]
    page = (await client.get(path)).text
    assert vehicle(page) == ""
    assert not [c for c in api.calls if c.path == "/garage"]


@FORMS
async def test_page_opens_without_garage(buyer: httpx.AsyncClient, api: FakeApi, path: str) -> None:
    api.overrides["/garage"] = lambda call: httpx.Response(503, json={"detail": "down"})
    response = await buyer.get(path)
    assert response.status_code == 200
    assert vehicle(response.text) == ""
