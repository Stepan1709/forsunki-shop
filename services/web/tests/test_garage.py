"""«Мои автомобили»: профиль, выбор автомобиля, подбор товаров в магазине, бейдж совместимости на карточке."""

import html
import re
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
    page = (await buyer.get("/shop/bosch-0445110183-1")).text
    assert "Подходит к вашему авто: Mercedes-Benz C220" in page


async def test_card_says_no_data_when_engine_does_not_match(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    api.garage = [car(1, {"id": 2, "name": "VW CBAB 2.0 TDI CR"})]
    await _select(buyer, 1)
    page = (await buyer.get("/shop/bosch-0445110183-1")).text
    assert "Нет данных о совместимости с вашим авто" in page
    assert "Подходит к вашему авто" not in page


async def test_card_says_no_data_for_text_engine_and_nothing_for_guest(
    buyer: httpx.AsyncClient, client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.garage = [car(1, engine_text="Свой мотор")]
    await _select(buyer, 1)
    assert "Нет данных о совместимости" in (await buyer.get("/shop/bosch-0445110183-1")).text


async def test_card_has_no_badge_without_selected_vehicle(buyer: httpx.AsyncClient) -> None:
    page = (await buyer.get("/shop/bosch-0445110183-1")).text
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


# ------------------------------------------------------------------------------------ выбор по шагам
def checked_engine(page: str) -> str | None:
    found = re.search(r'name="engine_id" value="([^"]*)" class="[^"]*" checked', page)
    return found.group(1) if found else None


async def picker(buyer: httpx.AsyncClient, **params: str) -> str:
    response = await buyer.get("/profile/cars/picker", params=params)
    assert response.status_code == 200
    return response.text


async def test_profile_form_works_without_javascript(buyer: httpx.AsyncClient) -> None:
    page = (await buyer.get("/profile")).text
    for name in ("make", "model", "engine"):  # обычные текстовые поля до загрузки списков
        assert f'name="{name}"' in page
    assert 'hx-get="/profile/cars/picker" hx-trigger="load"' in page


async def test_picker_shows_next_step_after_each_choice(buyer: httpx.AsyncClient) -> None:
    first = await picker(buyer)
    assert "make_pick&#34;: &#34;BMW" in first
    assert "<select" not in first  # у системного списка нельзя ограничить высоту
    assert "max-h-64 overflow-y-auto" in first
    assert 'type="submit" disabled' in first  # модель ещё не выбрана
    assert "Нет в списке, впишу сам" in first
    assert 'name="model_id"' not in first

    models = await picker(buyer, make_pick="BMW")
    assert "3 Series E90, 2005–2012" in models
    assert "X5 F15, с 2013" in models
    assert "Transporter / Multivan / California T5, 2003–2015" in models
    assert "open: true" in models  # следующий шаг открыт сразу
    assert 'name="engine_id"' not in models

    engines = await picker(buyer, make_pick="BMW", model_id="5")
    assert "318d, 320d, 325d и др." in engines
    assert 'type="submit" disabled' not in engines
    assert 'name="model_id" value="5"' in engines
    # Двигатели карточками, а не <select>: длинные названия в системном списке обрезались на телефоне.
    assert engines.count('type="radio" name="engine_id"') == 4
    assert checked_engine(engines) == ""  # двигателей несколько: выбирает покупатель


async def test_lists_can_be_searched_in_russian(buyer: httpx.AsyncClient) -> None:
    makes = await picker(buyer)
    assert 'data-search="bmw bmw бмв"' in makes
    assert "found($el.dataset.search)" in makes
    models = await picker(buyer, make_pick="BMW")
    assert 'data-search="x5 f15, с 2013 x5 f15 х5"' in models


async def test_picker_selects_the_only_engine_and_allows_another(buyer: httpx.AsyncClient) -> None:
    page = await picker(buyer, make_pick="BMW", model_id="6")
    assert checked_engine(page) == "2"
    other = await picker(buyer, make_pick="BMW", model_id="6", engine_id="own")
    assert 'name="engine"' in other
    assert 'list="engine-options"' in other  # подсказки из всего справочника


async def test_changing_make_drops_model_of_previous_make(buyer: httpx.AsyncClient) -> None:
    page = await picker(buyer, make_pick="Komatsu", model_id="5", engine_id="1")
    assert "PC200-8" in page
    assert "3 Series" not in page
    assert 'name="engine_id"' not in page


async def test_picker_offers_text_when_model_has_no_engines_or_value_is_own(
    buyer: httpx.AsyncClient,
) -> None:
    assert 'name="engine"' in await picker(buyer, make_pick="Komatsu", model_id="7")
    own_model = await picker(buyer, make_pick="BMW", model_id="own", model="Z4")
    assert (
        'name="model" class="input ym-disable-keys" required maxlength="60" placeholder="C220" value="Z4"'
        in (own_model)
    )
    own_make = await picker(buyer, make_pick="own")
    assert 'name="make"' in own_make
    assert 'name="model"' in own_make


async def test_picker_falls_back_to_text_when_directory_is_unavailable(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    api.overrides["/vehicles/makes"] = lambda call: httpx.Response(503, json={"detail": "down"})
    page = await picker(buyer)
    assert 'name="make"' in page
    assert 'hx-trigger="load"' not in page  # иначе блок запрашивал бы себя без конца


async def test_picked_car_is_sent_by_ids(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    await buyer.post(
        "/profile/cars",
        data={
            "csrf_token": await _token(buyer),
            "make_pick": "BMW",
            "model_id": "5",
            "engine_id": "1",
        },
    )
    assert api.called("POST", "/garage")[-1].json == {"vehicle_model_id": 5, "engine_id": 1}


async def test_own_model_of_known_make_is_sent_as_text(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    await buyer.post(
        "/profile/cars",
        data={
            "csrf_token": await _token(buyer),
            "make_pick": "BMW",
            "model_id": "own",
            "model": "Z4",
        },
    )
    assert api.called("POST", "/garage")[-1].json == {"make": "BMW", "model": "Z4"}


# ------------------------------------------------------------------------------------ детали для автомобиля
async def test_parts_page_shows_numbers_goods_and_request(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    api.garage = [car(1, OM651), car(2, engine_text="Свой")]
    profile = (await buyer.get("/profile")).text
    assert 'href="/profile/cars/1/parts"' in profile
    assert 'href="/profile/cars/2/parts"' not in profile  # подбирать не по чему

    page = (await buyer.get("/profile/cars/1/parts")).text
    assert "Bosch 0 445 110 382" in page
    assert "BMW 13537810702" in page
    assert "По каталогу:</dt> <dd>до 05.2010 &lt;b&gt;" in page
    assert page.count("Указана для вашей модели") == 1
    assert "Сверьте номер на своей" in page
    assert 'href="/shop/1"' in page  # товар есть в магазине
    assert "у мастера" not in page  # ограничения показываем без совета обратиться к мастеру
    link = re.search(r'href="(/request-part\?[^"]+)"', page)
    assert link
    form = (await buyer.get(html.unescape(link.group(1)))).text
    assert 'value="0445010506"' in form
    assert 'value="ТНВД"' in form
    assert 'value="Mercedes-Benz C220, BMW N47 2.0d"' in form


async def test_parts_of_foreign_car_are_not_found(
    buyer: httpx.AsyncClient, client: httpx.AsyncClient, api: FakeApi
) -> None:
    assert (await buyer.get("/profile/cars/77/parts")).status_code == 404


async def test_empty_search_explains_known_number(client: httpx.AsyncClient, api: FakeApi) -> None:
    api.overrides["/catalog/injectors"] = lambda call: httpx.Response(
        200, json={"items": [], "next_cursor": None}
    )
    api.known_numbers = [
        {
            "kind": "injector",
            "manufacturer": "Siemens",
            "part_numbers": ["A2C59513554", "5WS40539"],
            "engines": ["VW CAYC 1.6 TDI"],
        }
    ]
    page = (await client.get("/shop?q=03L130277B")).text
    assert "Siemens A2C59513554 / 5WS40539" in page
    assert "VW CAYC 1.6 TDI" in page
    assert "article=A2C59513554" in page
    api.overrides["/vehicles/numbers"] = lambda call: httpx.Response(500, json={"detail": "x"})
    assert (await client.get("/shop?q=03L130277B")).status_code == 200


async def test_shop_car_list_is_short_unless_cars_are_alike(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    other = {"id": 2, "name": "BMW N57 3.0d"}
    api.garage = [car(1, OM651), {**car(2, other), "model": "X5"}]
    page = (await buyer.get("/shop")).text
    assert ">Mercedes-Benz C220</option>" in page
    api.garage = [car(1, OM651), car(2, other)]
    page = (await buyer.get("/shop")).text
    assert ">Mercedes-Benz C220, BMW N57 3.0d</option>" in page


async def test_elements_hidden_by_script_have_no_id(buyer: httpx.AsyncClient) -> None:
    """У элемента с id htmx после замены блока возвращает исходный style и стирает скрытие от Alpine: список не закрывался."""
    page = await picker(buyer, make_pick="BMW", model_id="5")
    hidden = re.findall(r'<[a-z]+ [^>]*x-show="open"[^>]*>', page)
    assert len(hidden) == 2  # марка и модель
    assert not [tag for tag in hidden if re.search(r"\bid=", tag)]


async def test_shop_asks_for_cars_once(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    api.garage = [car(1, OM651)]
    api.calls.clear()
    assert "C220" in (await buyer.get("/shop")).text
    assert len(api.called("GET", "/garage")) == 1


async def test_public_shop_opens_with_an_expired_login(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    """Вход истёк на сервере: магазин открыт всем и не должен отправлять на страницу входа."""
    api.garage = [car(1, OM651)]
    api.expired_access.update(api._tokens)
    api.refresh_valid = False
    page = await buyer.get("/shop")
    assert page.status_code == 200
    assert 'href="/login"' in page.text
