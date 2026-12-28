"""Заявка на товар: баннер в магазине, кнопки на карточке, форма, ошибки, раздел заявок в админке."""

import html
import re
import uuid

import httpx
import pytest
from fastapi import FastAPI

from app.stats import VIEWS_PREFIX, today_key
from tests.conftest import csrf_of
from tests.fake_api import INJECTORS, REQUEST_BUSY, REQUEST_PART, FakeApi
from tests.test_garage import OM651, car

HTMX = {"HX-Request": "true"}
BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130.0 Safari/537.36"}


def data_for(token: str, **fields: str) -> dict[str, str]:
    base = {
        "csrf_token": token,
        "idem": str(uuid.uuid4()),
        "name": "Пётр",
        "phone": "+7 900 000-00-00",
        "email": "",
        "injector_id": "",
        "part_article": "0 445 110 183",
        "part_manufacturer": "Bosch",
        "part_name": "",
        "quantity": "3",
        "vehicle": "",
        "comment": "",
        "website": "",
        "consent": "on",
    }
    return {**base, **fields}


async def token_of(client: httpx.AsyncClient) -> str:
    return csrf_of((await client.get("/request-part")).text)


@pytest.fixture
def out_of_stock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(INJECTORS, 1, {**INJECTORS[1], "stock": 0})


# ------------------------------------------------------------------------------------ баннер и кнопки
async def test_shop_has_banner_above_the_filter(client: httpx.AsyncClient) -> None:
    page = (await client.get("/shop")).text
    assert "Не смогли найти нужный товар? Свяжитесь с нами." in page
    assert 'href="/request-part"' in page
    # Баннер между заголовком «Магазин» и формой фильтра.
    assert page.index("<h1") < page.index("Не смогли найти") < page.index('id="q"')


async def test_banner_is_not_repeated_in_htmx_results(client: httpx.AsyncClient) -> None:
    page = (await client.get("/shop?q=0445", headers=HTMX)).text
    assert "Не смогли найти" not in page


async def test_card_without_stock_offers_the_request(
    client: httpx.AsyncClient, out_of_stock: None
) -> None:
    page = (await client.get("/shop/bosch-0445110183-1")).text
    assert "Нет в наличии" in page
    assert 'href="/request-part?injector_id=1"' in page
    assert "Оставить заявку на товар" in page
    assert "Дозаказать" not in page


async def test_card_in_stock_offers_reorder(client: httpx.AsyncClient) -> None:
    page = (await client.get("/shop/bosch-0445110183-1")).text
    assert "Дозаказать товар" in page
    assert 'href="/request-part?injector_id=1"' in page
    assert "Оставить заявку на товар" not in page


async def test_repair_page_links_to_part_request(client: httpx.AsyncClient) -> None:
    page = (await client.get("/repair")).text
    assert 'href="/request-part"' in page
    assert "заявку на товар" in page


async def test_part_request_has_no_menu_item(client: httpx.AsyncClient) -> None:
    header = (await client.get("/")).text.split("</header>")[0]
    assert "/request-part" not in header


# ------------------------------------------------------------------------------------ форма
async def test_form_from_card_is_prefilled_but_quantity_is_empty(client: httpx.AsyncClient) -> None:
    page = (await client.get("/request-part?injector_id=1")).text
    assert 'name="injector_id" value="1"' in page
    assert 'value="0 445 110 183"' in page
    assert 'value="Bosch"' in page
    assert "Форсунка Bosch 0445110183" in page
    quantity = re.search(r'<input id="quantity"[^>]*>', page)
    assert quantity
    assert "required" in quantity.group(0)
    assert 'value=""' in quantity.group(0)  # количество не подставляется


async def test_form_from_banner_is_empty(client: httpx.AsyncClient) -> None:
    page = (await client.get("/request-part")).text
    assert 'name="injector_id" value=""' in page
    assert (
        'id="part_article" name="part_article" class="input ym-disable-keys" maxlength="100" placeholder="0 445 110 183" value=""'
        in page
    )
    assert "Комментарий к заказу" in page
    assert "Что случилось" not in page


async def test_hidden_product_gives_404_instead_of_prefill(client: httpx.AsyncClient) -> None:
    assert (await client.get("/request-part?injector_id=2")).status_code == 404  # снят с продажи
    assert (await client.get("/request-part?injector_id=999")).status_code == 404
    assert (await client.get("/request-part?injector_id=abc")).status_code == 422


async def test_form_uses_selected_car(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    api.garage = [car(1, OM651)]
    token = csrf_of((await buyer.get("/profile")).text)
    await buyer.post(
        "/profile/cars/select", data={"csrf_token": token, "car_id": "1", "next": "/shop"}
    )
    page = (await buyer.get("/request-part")).text
    assert "Mercedes-Benz C220 (Mercedes-Benz OM651 2.1 CDI)" in page


async def test_form_has_honeypot_and_csrf(client: httpx.AsyncClient) -> None:
    page = (await client.get("/request-part")).text
    assert 'name="website"' in page
    assert 'name="csrf_token"' in page
    assert 'hx-post="/request-part"' in page


# ------------------------------------------------------------------------------------ отправка
async def test_submit_sends_payload_with_key_and_shows_confirmation(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    page = (await client.get("/request-part?injector_id=1")).text
    idem = re.search(r'name="idem" value="([^"]+)"', page).group(1)  # type: ignore[union-attr]
    data = data_for(
        csrf_of(page), idem=idem, injector_id="1", part_name="Форсунка", comment=" Срочно "
    )
    response = await client.post("/request-part", data=data, headers=HTMX)
    assert "Заявка на товар принята" in response.text
    call = api.called("POST", "/part-requests")[-1]
    assert call.headers["idempotency-key"] == idem
    assert call.json["injector_id"] == 1
    assert call.json["quantity"] == 3
    assert call.json["comment"] == "Срочно"
    assert call.json["email"] is None
    assert call.json["website"] == ""

    no_js = await client.post("/request-part", data=data)
    assert no_js.status_code == 200
    assert "<html" in no_js.text
    assert "Заявка на товар принята" in no_js.text


@pytest.mark.parametrize(
    ("patch", "message"),
    [
        ({"quantity": ""}, "Укажите количество"),
        ({"quantity": "0"}, "Укажите количество"),
        ({"quantity": "1000"}, "Укажите количество"),
        ({"quantity": "abc"}, "Укажите количество"),
        ({"phone": "", "email": ""}, "Укажите телефон или email"),
        (
            {"part_article": "", "part_manufacturer": "", "part_name": ""},
            "Укажите артикул, производителя",
        ),
        ({"name": "А"}, "Укажите имя"),
    ],
)
async def test_invalid_form_is_not_sent_and_keeps_input(
    client: httpx.AsyncClient, api: FakeApi, patch: dict[str, str], message: str
) -> None:
    token = await token_of(client)
    response = await client.post(
        "/request-part", data=data_for(token, comment="Мой текст", **patch)
    )
    assert response.status_code == 422
    assert message in response.text
    assert "Мой текст" in response.text  # введённое не потеряно
    assert not api.called("POST", "/part-requests")


async def test_rate_limit_message(client: httpx.AsyncClient) -> None:
    token = await token_of(client)
    response = await client.post("/request-part", data=data_for(token, name="Бот"))
    assert response.status_code == 429
    assert "Слишком много попыток" in response.text


async def test_removed_product_message(client: httpx.AsyncClient) -> None:
    token = await token_of(client)
    response = await client.post("/request-part", data=data_for(token, injector_id="2"))
    assert response.status_code == 422
    assert "снят с продажи" in response.text


async def test_part_request_page_is_not_counted_as_a_visit(
    client: httpx.AsyncClient, app: FastAPI
) -> None:
    async def views() -> int:
        raw = await app.state.redis.get(f"{VIEWS_PREFIX}{today_key()}")
        return int(raw) if raw else 0

    await client.get("/request-part", headers=BROWSER)
    await client.get("/request-part?injector_id=1", headers=BROWSER)
    assert await views() == 0
    await client.get("/shop", headers=BROWSER)  # обычные страницы по-прежнему считаются
    assert await views() == 1


# ------------------------------------------------------------------------------------ админка
async def test_admin_requests_have_kind_switch_and_forward_it(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    page = (await admin.get("/admin/repair/requests")).text
    for label in ("На ремонт", "На товар"):
        assert label in page
    assert "Заявка на ремонт" in page
    assert "Заявка на товар" in page
    part_only = (await admin.get("/admin/repair/requests?kind=part&status=NEW")).text
    params = api.called("GET", "/admin/repair/requests")[-1].params
    assert (params["kind"], params["status"]) == ("part", "NEW")
    assert "Анна Кузнецова" in part_only
    assert "Пётр Сидоров" not in part_only
    await admin.get("/admin/repair/requests?kind=что-то")  # неизвестный тип не уходит в api
    assert "kind" not in api.called("GET", "/admin/repair/requests")[-1].params


async def test_part_request_card_shows_product_quantity_and_comment(
    admin: httpx.AsyncClient,
) -> None:
    page = (await admin.get("/admin/repair/requests?kind=part")).text
    assert "Denso 095000-5550 Форсунка Denso" in page
    assert 'href="/shop/2"' in page  # ссылка на товар
    assert "4 шт." in page
    assert "Комментарий к заказу" in page
    assert "&lt;b&gt;одной&lt;/b&gt;" in page  # данные от api экранируются
    assert "<b>одной</b>" not in page


async def test_part_request_has_process_and_reject_but_no_accept(admin: httpx.AsyncClient) -> None:
    page = (await admin.get("/admin/repair/requests?kind=part")).text
    assert f'action="/admin/repair/requests/{REQUEST_PART}/process"' in page
    assert f'action="/admin/repair/requests/{REQUEST_PART}/reject"' in page
    assert f'action="/admin/repair/requests/{REQUEST_PART}/accept"' not in page


async def test_master_sees_part_requests_without_buttons(master: httpx.AsyncClient) -> None:
    page = (await master.get("/admin/repair/requests?kind=part")).text
    assert "Анна Кузнецова" in page
    assert "/process" not in page
    assert "/reject" not in page


async def test_process_goes_to_api_and_returns_to_the_part_list(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await admin.get("/admin/repair/requests?kind=part")).text)
    response = await admin.post(
        f"/admin/repair/requests/{REQUEST_PART}/process", data={"csrf_token": token}
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/repair/requests?kind=part"
    assert api.called("POST", f"/admin/repair/requests/{REQUEST_PART}/process")


async def test_process_conflict_is_flashed(admin: httpx.AsyncClient) -> None:
    token = csrf_of((await admin.get("/admin/repair/requests?kind=part")).text)
    response = await admin.post(
        f"/admin/repair/requests/{REQUEST_BUSY}/process", data={"csrf_token": token}
    )
    assert response.status_code == 303
    assert "уже обработана" in (await admin.get("/admin/repair/requests?kind=part")).text


async def test_process_is_admin_only(master: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await master.get("/admin/repair/requests")).text)
    response = await master.post(
        f"/admin/repair/requests/{REQUEST_PART}/process", data={"csrf_token": token}
    )
    assert response.status_code == 403
    assert not api.called("POST", f"/admin/repair/requests/{REQUEST_PART}/process")


# ------------------------------------------------------------------------------------ заявка из пустого поиска
def value_of(page: str, name: str) -> str:
    found = re.search(rf'<input id="{name}" [^>]*value="([^"]*)"', page)
    assert found, name
    return html.unescape(found.group(1))


@pytest.mark.parametrize("headers", [{}, HTMX])
async def test_empty_search_links_to_prefilled_request(
    client: httpx.AsyncClient, api: FakeApi, headers: dict[str, str]
) -> None:
    api.overrides["/catalog/injectors"] = lambda call: httpx.Response(
        200, json={"items": [], "next_cursor": None}
    )
    query = "q=0445+999&class=injectors&manufacturer=bosch&type=common_rail&actuator=piezo"
    page = (await client.get(f"/shop?{query}&condition=new&vehicle=1", headers=headers)).text
    assert "Напишите нам" not in page
    link = re.search(r'href="(/request-part\?[^"]+)">Оставьте заявку</a>', page)
    assert link

    form = (await client.get(html.unescape(link.group(1)))).text
    assert value_of(form, "part_article") == "0445 999"
    assert value_of(form, "part_manufacturer") == "Bosch"
    assert value_of(form, "part_name") == "Форсунки, Common Rail"
    assert "Привод: Пьезо\nСостояние: Новая\nТип техники: " in form
    assert value_of(form, "quantity") == ""  # количество клиент вводит сам


@pytest.mark.parametrize(
    ("q", "field"),
    [
        ("0 445 110 183", "part_article"),
        ("0445", "part_article"),
        ("A2C59513556", "part_article"),
        ("095000-5550", "part_article"),
        ("OM651", "vehicle"),
        ("Sprinter 2.1 CDI", "vehicle"),
        ("распылитель", "part_name"),
    ],
)
async def test_search_text_goes_to_the_right_field(
    client: httpx.AsyncClient, q: str, field: str
) -> None:
    page = (await client.get("/request-part", params={"q": q, "class": "injectors"})).text
    assert value_of(page, field) == q
    if field != "part_name":  # без этого поля поиск только по двигателю не прошёл бы проверку формы
        assert value_of(page, "part_name") == "Форсунки"


async def test_request_page_survives_bad_values_and_escapes_text(
    client: httpx.AsyncClient, api: FakeApi
) -> None:
    api.overrides["/catalog/types"] = lambda call: httpx.Response(500, json={"detail": "x"})
    params = {
        "q": '"><script>alert(1)</script>',
        "class": "nope",
        "type": "x",
        "condition": "bad",
        "vehicle": "zzz",
    }
    page = await client.get("/request-part", params=params)
    assert page.status_code == 200
    assert "<script>alert(1)" not in page.text
    assert value_of(page.text, "part_name") == ""
