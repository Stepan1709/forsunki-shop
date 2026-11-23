"""Раздел «Клиенты» (ремонт): страницы для мастера и администратора, приём заявок, ручные действия."""

import httpx

from tests.conftest import csrf_of
from tests.fake_api import CLIENT_ID, REQUEST_BUSY, REQUEST_NEW, REQUEST_TAKEN, FakeApi

HTMX = {"HX-Request": "true"}
READ_PAGES = [
    "/admin/repair",
    "/admin/repair?q=ivan",
    "/admin/repair/clients",
    f"/admin/repair/clients/{CLIENT_ID}",
    "/admin/repair/requests",
    "/admin/repair/accounts",
]


def mutations(api: FakeApi) -> list[str]:
    """Вызовы api, меняющие данные раздела (всё, кроме чтения)."""
    return [
        f"{c.method} {c.path}"
        for c in api.calls
        if c.path.startswith("/admin/repair") and c.method != "GET"
    ]


# ------------------------------------------------------------------------------------ доступ и меню
async def test_master_and_admin_can_read_every_page(master: httpx.AsyncClient) -> None:
    for path in READ_PAGES:
        assert (await master.get(path)).status_code == 200, path


async def test_admin_can_read_every_page(admin: httpx.AsyncClient) -> None:
    for path in READ_PAGES:
        assert (await admin.get(path)).status_code == 200, path


async def test_customer_is_denied_and_guest_goes_to_login(
    buyer: httpx.AsyncClient, api: FakeApi
) -> None:
    for path in READ_PAGES:
        assert (await buyer.get(path)).status_code == 403, path
    assert not [c for c in api.calls if c.path.startswith("/admin/repair")]  # до api не дошли
    assert 'href="/admin/repair"' not in (await buyer.get("/shop")).text


async def test_guest_is_redirected_to_login(client: httpx.AsyncClient) -> None:
    response = await client.get("/admin/repair")
    assert response.status_code == 303
    assert response.headers["location"].startswith("/login")


async def test_menu_shows_clients_link_to_staff_only(master: httpx.AsyncClient) -> None:
    page = (await master.get("/shop")).text
    assert 'href="/admin/repair"' in page
    assert 'href="/admin/products"' not in page  # у мастера нет админских разделов


async def test_admin_menu_has_clients_link(admin: httpx.AsyncClient) -> None:
    assert 'href="/admin/repair"' in (await admin.get("/shop")).text


# ------------------------------------------------------------------------------------ поиск
async def test_search_shows_clients_requests_and_accounts(
    master: httpx.AsyncClient, api: FakeApi
) -> None:
    page = (await master.get("/admin/repair?q=916 123")).text
    assert api.called("GET", "/admin/repair/search")[-1].params == {"q": "916 123"}
    assert "Клиенты (1)" in page
    assert "Иван Петров" in page
    assert "Заявки с сайта без ремонта (1)" in page
    assert "Пётр Сидоров" in page
    assert "Аккаунты на сайте (1)" in page
    assert "ivan@example.com" in page


async def test_short_search_query_shows_hint(master: httpx.AsyncClient) -> None:
    page = (await master.get("/admin/repair?q=ab")).text
    assert "Введите не менее 3 символов" in page


# ------------------------------------------------------------------------------------ клиенты
async def test_clients_list_shows_badges_and_last_job(master: httpx.AsyncClient) -> None:
    page = (await master.get("/admin/repair/clients")).text
    assert "заявка с сайта" in page
    assert "визитка" in page
    assert "аккаунт на сайте" in page
    assert "Mercedes Sprinter" in page


async def test_clients_list_load_more_returns_only_rows_for_htmx(
    master: httpx.AsyncClient, api: FakeApi
) -> None:
    api.overrides["/admin/repair/clients"] = lambda call: httpx.Response(
        200, json={"items": [], "next_cursor": "c2" if not call.params.get("cursor") else None}
    )
    first = (await master.get("/admin/repair/clients")).text
    assert "Показать ещё" in first
    assert "cursor=c2" in first
    partial = await master.get("/admin/repair/clients?cursor=c2", headers=HTMX)
    assert "<html" not in partial.text  # только строки таблицы


async def test_client_card_for_admin_has_edit_and_new_job_forms(admin: httpx.AsyncClient) -> None:
    page = (await admin.get(f"/admin/repair/clients/{CLIENT_ID}")).text
    assert f'action="/admin/repair/clients/{CLIENT_ID}"' in page
    assert f'action="/admin/repair/clients/{CLIENT_ID}/jobs"' in page
    assert "История ремонтов (1)" in page
    assert "Mercedes Sprinter" in page
    assert "В работе" in page


async def test_client_card_for_master_is_read_only(master: httpx.AsyncClient) -> None:
    page = (await master.get(f"/admin/repair/clients/{CLIENT_ID}")).text
    assert "Mercedes Sprinter" in page
    assert "Иван Петров" in page
    assert f'action="/admin/repair/clients/{CLIENT_ID}"' not in page
    assert "Новый ремонт" not in page


async def test_client_card_escapes_data_from_api(master: httpx.AsyncClient) -> None:
    page = (await master.get(f"/admin/repair/clients/{CLIENT_ID}")).text
    assert "<b>на холодную</b>" not in page
    assert "&lt;b&gt;на холодную&lt;/b&gt;" in page
    assert "<i>мастера</i>" not in page


async def test_unknown_client_is_404(master: httpx.AsyncClient) -> None:
    assert (
        await master.get("/admin/repair/clients/99999999-9999-4999-8999-999999999999")
    ).status_code == 404


# ------------------------------------------------------------------------------------ заявки
async def test_admin_sees_accept_and_reject_for_new_requests_only(admin: httpx.AsyncClient) -> None:
    page = (await admin.get("/admin/repair/requests")).text
    assert f'action="/admin/repair/requests/{REQUEST_NEW}/accept"' in page
    assert f'action="/admin/repair/requests/{REQUEST_NEW}/reject"' in page
    assert f'action="/admin/repair/requests/{REQUEST_TAKEN}/accept"' not in page
    assert f"/admin/repair/clients/{CLIENT_ID}" in page  # у принятой ссылка на клиента


async def test_master_sees_requests_without_action_buttons(master: httpx.AsyncClient) -> None:
    page = (await master.get("/admin/repair/requests")).text
    assert "Пётр Сидоров" in page
    assert "/accept" not in page
    assert "/reject" not in page


async def test_status_filter_is_forwarded(master: httpx.AsyncClient, api: FakeApi) -> None:
    page = (await master.get("/admin/repair/requests?status=NEW")).text
    assert api.called("GET", "/admin/repair/requests")[-1].params["status"] == "NEW"
    assert "Пётр Сидоров" in page
    await master.get("/admin/repair/requests?status=что-то")  # неизвестный статус не уходит в api
    assert "status" not in api.called("GET", "/admin/repair/requests")[-1].params


# ------------------------------------------------------------------------------------ действия администратора
async def test_accept_sends_only_filled_edits_and_opens_client(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await admin.get("/admin/repair/requests")).text)
    response = await admin.post(
        f"/admin/repair/requests/{REQUEST_NEW}/accept",
        data={
            "csrf_token": token,
            "name": "  Пётр Иванович ",
            "phone": "",
            "problem": "Новая проблема",
        },
    )
    assert response.status_code == 303
    assert response.headers["location"] == f"/admin/repair/clients/{CLIENT_ID}"
    sent = api.called("POST", f"/admin/repair/requests/{REQUEST_NEW}/accept")[-1].json
    assert sent == {
        "name": "Пётр Иванович",
        "problem": "Новая проблема",
    }  # пустые поля не отправляются
    assert "Заявка принята" in (await admin.get(f"/admin/repair/clients/{CLIENT_ID}")).text


async def test_accept_conflict_is_shown_as_message(admin: httpx.AsyncClient) -> None:
    token = csrf_of((await admin.get("/admin/repair/requests")).text)
    response = await admin.post(
        f"/admin/repair/requests/{REQUEST_BUSY}/accept", data={"csrf_token": token}
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/repair/requests"
    assert "Заявка уже обработана" in (await admin.get("/admin/repair/requests")).text


async def test_reject_works_and_conflict_is_reported(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await admin.get("/admin/repair/requests")).text)
    await admin.post(f"/admin/repair/requests/{REQUEST_NEW}/reject", data={"csrf_token": token})
    assert api.called("POST", f"/admin/repair/requests/{REQUEST_NEW}/reject")
    assert "Заявка отклонена." in (await admin.get("/admin/repair/requests")).text
    await admin.post(f"/admin/repair/requests/{REQUEST_BUSY}/reject", data={"csrf_token": token})
    assert "Заявка уже обработана" in (await admin.get("/admin/repair/requests")).text


async def test_new_client_form_and_creation(admin: httpx.AsyncClient, api: FakeApi) -> None:
    page = (await admin.get("/admin/repair/clients/new")).text
    assert "Новый клиент" in page
    token = csrf_of(page)
    response = await admin.post(
        "/admin/repair/clients",
        data={
            "csrf_token": token,
            "name": " Сергей Волков ",
            "phone": "8 903 555-11-22",
            "email": "",
            "source_note": "визитка",
            "comment": "",
        },
    )
    assert response.status_code == 303
    assert response.headers["location"] == f"/admin/repair/clients/{CLIENT_ID}"
    assert api.called("POST", "/admin/repair/clients")[-1].json == {
        "name": "Сергей Волков",
        "phone": "8 903 555-11-22",
        "email": None,
        "source_note": "визитка",
        "comment": None,
    }  # пустые поля уходят как null


async def test_duplicate_phone_shows_link_to_existing_client(admin: httpx.AsyncClient) -> None:
    token = csrf_of((await admin.get("/admin/repair/clients/new")).text)
    response = await admin.post(
        "/admin/repair/clients",
        data={"csrf_token": token, "name": "Дубль", "phone": "8 916 123-45-67"},
    )
    assert response.status_code == 422
    assert "Клиент с таким телефоном уже есть" in response.text
    assert f'href="/admin/repair/clients/{CLIENT_ID}"' in response.text  # переход к существующему
    assert 'value="Дубль"' in response.text  # введённое сохранено


async def test_new_client_validation_does_not_call_api(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await admin.get("/admin/repair/clients/new")).text)
    no_contacts = await admin.post(
        "/admin/repair/clients", data={"csrf_token": token, "name": "Иван"}
    )
    short_name = await admin.post(
        "/admin/repair/clients", data={"csrf_token": token, "name": "И", "phone": "89161112233"}
    )
    assert no_contacts.status_code == short_name.status_code == 422
    assert "Укажите телефон или почту" in no_contacts.text
    assert "Укажите имя" in short_name.text
    assert not mutations(api)


async def test_edit_client_sends_null_for_cleared_fields(
    admin: httpx.AsyncClient, api: FakeApi
) -> None:
    token = csrf_of((await admin.get(f"/admin/repair/clients/{CLIENT_ID}")).text)
    await admin.post(
        f"/admin/repair/clients/{CLIENT_ID}",
        data={
            "csrf_token": token,
            "name": "Иван Петров",
            "phone": "",
            "email": "new@example.com",
            "comment": "",
        },
    )
    assert api.called("PATCH", f"/admin/repair/clients/{CLIENT_ID}")[-1].json == {
        "name": "Иван Петров",
        "phone": None,
        "email": "new@example.com",
        "source_note": None,
        "comment": None,
    }
    assert (
        "Данные клиента сохранены." in (await admin.get(f"/admin/repair/clients/{CLIENT_ID}")).text
    )


async def test_edit_client_conflict_and_validation(admin: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await admin.get(f"/admin/repair/clients/{CLIENT_ID}")).text)
    await admin.post(
        f"/admin/repair/clients/{CLIENT_ID}",
        data={"csrf_token": token, "name": "Иван Петров", "phone": "занят"},
    )
    assert (
        "Клиент с таким телефоном уже есть"
        in (await admin.get(f"/admin/repair/clients/{CLIENT_ID}")).text
    )
    await admin.post(
        f"/admin/repair/clients/{CLIENT_ID}", data={"csrf_token": token, "name": "И", "phone": "1"}
    )
    assert (
        len(api.called("PATCH", f"/admin/repair/clients/{CLIENT_ID}")) == 1
    )  # второй запрос не ушёл


async def test_new_job_is_sent_and_validated(admin: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await admin.get(f"/admin/repair/clients/{CLIENT_ID}")).text)
    path = f"/admin/repair/clients/{CLIENT_ID}/jobs"
    ok = await admin.post(
        path, data={"csrf_token": token, "vehicle": "ВАЗ 2114", "problem": "Дымит", "injector": ""}
    )
    assert ok.status_code == 303
    assert api.called("POST", f"/admin/repair/clients/{CLIENT_ID}/jobs")[-1].json == {
        "vehicle": "ВАЗ 2114",
        "problem": "Дымит",
        "injector": None,
    }
    await admin.post(path, data={"csrf_token": token, "vehicle": "В", "problem": "ы"})
    assert len(api.called("POST", f"/admin/repair/clients/{CLIENT_ID}/jobs")) == 1
    assert "Укажите автомобиль" in (await admin.get(f"/admin/repair/clients/{CLIENT_ID}")).text


# ------------------------------------------------------------------------------------ защита действий
async def test_actions_require_csrf(admin: httpx.AsyncClient, api: FakeApi) -> None:
    for path in (
        "/admin/repair/clients",
        f"/admin/repair/clients/{CLIENT_ID}",
        f"/admin/repair/clients/{CLIENT_ID}/jobs",
        f"/admin/repair/requests/{REQUEST_NEW}/accept",
        f"/admin/repair/requests/{REQUEST_NEW}/reject",
    ):
        assert (await admin.post(path, data={"name": "x"})).status_code == 403, path
    assert not mutations(api)


async def test_master_cannot_use_admin_actions(master: httpx.AsyncClient, api: FakeApi) -> None:
    token = csrf_of((await master.get("/admin/repair/requests")).text)
    for path in (
        "/admin/repair/clients",
        f"/admin/repair/clients/{CLIENT_ID}",
        f"/admin/repair/clients/{CLIENT_ID}/jobs",
        f"/admin/repair/requests/{REQUEST_NEW}/accept",
        f"/admin/repair/requests/{REQUEST_NEW}/reject",
    ):
        response = await master.post(
            path,
            data={
                "csrf_token": token,
                "name": "Иван",
                "phone": "89161112233",
                "vehicle": "ВАЗ",
                "problem": "Дымит",
            },
        )
        assert response.status_code == 403, path
    assert (await master.get("/admin/repair/clients/new")).status_code == 403
    assert not mutations(api)


# ------------------------------------------------------------------------------------ аккаунты
async def test_accounts_page_is_read_only_and_hides_nothing_secret(
    master: httpx.AsyncClient,
) -> None:
    page = (await master.get("/admin/repair/accounts")).text
    assert "ivan@example.com" in page
    assert "Только чтение" in page
    assert (
        'method="post" action="/admin/repair' not in page
    )  # форм изменения нет (кроме «Выйти» в шапке)
