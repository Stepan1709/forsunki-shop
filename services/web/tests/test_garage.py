"""«Мои автомобили»: профиль, выбор автомобиля, подбор товаров в магазине, бейдж совместимости на карточке."""

from typing import Any

import httpx

from tests.conftest import csrf_of
from tests.fake_api import FakeApi

OM651 = {"id": 1, "name": "Mercedes-Benz OM651 2.1 CDI"}


def car(
    car_id: int = 1, engine: dict[str, Any] | None = None, engine_text: str | None = None
) -> dict[str, Any]:
    return {
        "id": car_id,
        "make": "Mercedes-Benz",
        "model": "C220",
        "engine": engine,
        "engine_text": engine_text,
    }


async def _token(buyer: httpx.AsyncClient) -> str:
    return csrf_of((await buyer.get("/profile")).text)


async def _select(buyer: httpx.AsyncClient, car_id: int, next_: str = "/shop") -> httpx.Response:
    return await buyer.post(
        "/profile/cars/select",
        data={"csrf_token": await _token(buyer), "car_id": str(car_id), "next": next_},
    )


# ------------------------------------------------------------------------------------ профиль
async def test_profile_lists_vehicles_and_shows_hints(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    api.garage = [car(1, OM651), car(2, engine_text="Редкий мотор"), car(3)]
    page = (await buyer.get("/profile")).text
    assert "Mercedes-Benz OM651 2.1 CDI" in page
    assert "Редкий мотор (вне справочника: подбор по нему не работает)" in page
    assert "Двигатель не указан" in page
    assert 'action="/profile/cars/2/delete"' in page


async def test_profile_without_vehicles(buyer: httpx.AsyncClient) -> None:
    page = (await buyer.get("/profile")).text
    assert "Автомобилей пока нет." in page
    assert 'action="/profile/cars"' in page  # форма добавления


async def test_add_vehicle_with_exact_directory_engine_sends_engine_id(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    response = await buyer.post(
        "/profile/cars",
        data={
            "csrf_token": await _token(buyer),
            "make": " Mercedes-Benz ",
            "model": "C220",
            "engine": "mercedes-benz om651 2.1 cdi",  # регистр не важен
        },
    )
    assert response.status_code == 303
    assert api.called("POST", "/garage")[-1].json == {
        "make": "Mercedes-Benz",
        "model": "C220",
        "engine_id": 1,
    }
    assert "Автомобиль добавлен." in (await buyer.get("/profile")).text


async def test_add_vehicle_with_unknown_engine_is_saved_as_text(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    await buyer.post(
        "/profile/cars",
        data={
            "csrf_token": await _token(buyer),
            "make": "BMW",
            "model": "X5",
            "engine": "Свой мотор",
        },
    )
    assert api.called("POST", "/garage")[-1].json == {
        "make": "BMW",
        "model": "X5",
        "engine_text": "Свой мотор",
    }


async def test_add_vehicle_without_engine(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    await buyer.post(
        "/profile/cars", data={"csrf_token": await _token(buyer), "make": "BMW", "model": "X5"}
    )
    assert api.called("POST", "/garage")[-1].json == {"make": "BMW", "model": "X5"}


async def test_invalid_vehicle_does_not_call_api(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    token = await _token(buyer)
    await buyer.post("/profile/cars", data={"csrf_token": token, "make": "a", "model": "X"})
    await buyer.post("/profile/cars", data={"csrf_token": token, "make": "BMW", "model": "  "})
    assert not api.called("POST", "/garage")
    assert "Укажите марку" in (await buyer.get("/profile")).text


async def test_limit_message_from_api_is_shown(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    api.garage = [car(n) for n in range(1, 6)]
    await buyer.post(
        "/profile/cars",
        data={"csrf_token": await _token(buyer), "make": "BMW", "model": "X5"},
    )
    assert "не больше 5" in (await buyer.get("/profile")).text


async def test_new_vehicle_becomes_selected_and_delete_clears_selection(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    token = await _token(buyer)
    await buyer.post("/profile/cars", data={"csrf_token": token, "make": "BMW", "model": "X5"})
    assert "выбран для подбора" in (await buyer.get("/profile")).text
    await buyer.post("/profile/cars/1/delete", data={"csrf_token": token})
    page = (await buyer.get("/profile")).text
    assert "выбран для подбора" not in page
    assert "Автомобиль удалён." in page
    again = await buyer.post("/profile/cars/1/delete", data={"csrf_token": token})
    assert again.status_code == 303
    assert "не найден" in (await buyer.get("/profile")).text


async def test_engine_suggestions_come_from_the_directory(buyer: httpx.AsyncClient) -> None:
    page = (await buyer.get("/profile/cars/engines?engine=om65")).text
    assert '<option value="Mercedes-Benz OM651 2.1 CDI">' in page
    assert "CBAB" not in page
    assert (
        "<option" not in (await buyer.get("/profile/cars/engines?engine=o")).text
    )  # слишком коротко


async def test_engine_suggestions_are_not_given_to_guests(client: httpx.AsyncClient) -> None:
    assert "<option" not in (await client.get("/profile/cars/engines?engine=om65")).text


# ------------------------------------------------------------------------------------ выбор автомобиля и подбор
async def test_select_vehicle_and_return_to_shop(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    api.garage = [car(1, OM651)]
    response = await _select(buyer, 1, "/shop?class=injectors")
    assert response.status_code == 303
    assert response.headers["location"] == "/shop?class=injectors"
    page = (await buyer.get("/shop")).text
    assert "Подходит к моему авто: Mercedes-Benz C220, Mercedes-Benz OM651 2.1 CDI" in page
    assert 'name="fit"' in page


async def test_foreign_or_unknown_vehicle_cannot_be_selected(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    api.garage = [car(1, OM651)]
    await _select(buyer, 1)
    await _select(buyer, 999)  # чужого или несуществующего автомобиля нет в списке пользователя
    assert 'name="fit"' not in (await buyer.get("/shop")).text  # выбор сброшен


async def test_select_redirect_is_limited_to_shop_pages(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    api.garage = [car(1, OM651)]
    for evil in ("https://evil.example/", "//evil.example/", "/admin/products", "javascript:1"):
        response = await _select(buyer, 1, evil)
        assert response.headers["location"] == "/profile", evil


async def test_empty_selection_clears_the_choice(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    api.garage = [car(1, OM651)]
    await _select(buyer, 1)
    await buyer.post(
        "/profile/cars/select",
        data={"csrf_token": await _token(buyer), "car_id": "", "next": "/shop"},
    )
    assert 'name="fit"' not in (await buyer.get("/shop")).text


async def test_fit_filter_sends_engine_id_to_api(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    api.garage = [car(1, OM651)]
    await _select(buyer, 1)
    await buyer.get("/shop?fit=1")
    assert api.called("GET", "/catalog/injectors")[-1].params["engine_id"] == "1"
    await buyer.get("/shop")
    assert (
        "engine_id" not in api.called("GET", "/catalog/injectors")[-1].params
    )  # без галочки не фильтруем


async def test_fit_is_kept_in_show_more_link_and_hides_new_block(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    from tests.fake_api import INJECTORS

    api.garage = [car(1, OM651)]
    await _select(buyer, 1)
    api.overrides["/catalog/injectors"] = lambda call: httpx.Response(
        200, json={"items": [INJECTORS[1]], "next_cursor": "c2"}
    )
    page = (await buyer.get("/shop?fit=1", headers={"HX-Request": "true"})).text
    assert "fit=1" in page
    assert "cursor=c2" in page
    await buyer.get("/shop?fit=1")
    assert not api.called("GET", "/catalog/new")  # с фильтром блока новинок нет


async def test_vehicle_without_directory_engine_explains_why_no_fit_filter(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    api.garage = [car(1, engine_text="Свой мотор")]
    await _select(buyer, 1)
    page = (await buyer.get("/shop?fit=1")).text
    assert 'name="fit"' not in page
    assert "вне справочника: подбор по нему не работает" in page
    assert "engine_id" not in api.called("GET", "/catalog/injectors")[-1].params


async def test_guest_sees_no_vehicle_controls(client: httpx.AsyncClient, api: FakeApi) -> None:
    page = (await client.get("/shop?fit=1")).text
    assert "Мой автомобиль" not in page
    assert not api.called("GET", "/garage")
    assert "engine_id" not in api.called("GET", "/catalog/injectors")[-1].params


async def test_shop_works_when_garage_is_unavailable(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    api.overrides["/garage"] = lambda call: httpx.Response(
        503, json={"title": "down", "detail": "down", "status": 503}
    )
    assert (await buyer.get("/shop")).status_code == 200


# ------------------------------------------------------------------------------------ карточка
async def test_card_shows_fit_badge_for_matching_engine(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    api.garage = [car(1, OM651)]  # товар 1 подходит к двигателю 1
    await _select(buyer, 1)
    page = (await buyer.get("/shop/1")).text
    assert "Подходит к вашему авто: Mercedes-Benz C220" in page


async def test_card_says_no_data_when_engine_does_not_match(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    api.garage = [car(1, {"id": 2, "name": "VW CBAB 2.0 TDI CR"})]
    await _select(buyer, 1)
    page = (await buyer.get("/shop/1")).text
    assert "Нет данных о совместимости с вашим авто" in page
    assert "Подходит к вашему авто" not in page


async def test_card_says_no_data_for_text_engine_and_nothing_for_guest(
    buyer: httpx.AsyncClient, client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.garage = [car(1, engine_text="Свой мотор")]
    await _select(buyer, 1)
    assert "Нет данных о совместимости" in (await buyer.get("/shop/1")).text


async def test_card_has_no_badge_without_selected_vehicle(buyer: httpx.AsyncClient) -> None:
    page = (await buyer.get("/shop/1")).text
    assert "совместимости" not in page
    assert "Подходит к вашему авто" not in page


# ------------------------------------------------------------------------------------ защита
async def test_vehicle_actions_require_login_and_csrf(
    client: httpx.AsyncClient, buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    assert (
        await buyer.post("/profile/cars", data={"make": "BMW", "model": "X5"})
    ).status_code == 403  # без CSRF-токена
    assert (await buyer.post("/profile/cars/1/delete", data={})).status_code == 403
    assert not api.called("POST", "/garage")
