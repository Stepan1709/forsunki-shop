"""Аналоги: симметричная связь оригинал и аналог, карточка со связанными товарами, правка в админке."""

from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy import text

from tests.integration.test_catalog_admin import new_injector
from tests.integration.test_product_classes import make_class, make_item

ADMIN = "/admin/catalog"


async def link(
    client: httpx.AsyncClient, headers: dict[str, str], first: int, second: int
) -> httpx.Response:
    return await client.post(f"{ADMIN}/injectors/{first}/analogs/{second}", headers=headers)


async def card(client: httpx.AsyncClient, injector_id: int) -> dict[str, Any]:
    response = await client.get(f"/catalog/injectors/{injector_id}")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def mark_analog(
    client: httpx.AsyncClient, headers: dict[str, str], injector_id: int, value: bool = True
) -> None:
    response = await client.patch(
        f"{ADMIN}/injectors/{injector_id}", json={"is_analog": value}, headers=headers
    )
    assert response.status_code == 200, response.text


# ------------------------------------------------------------------------------------ связь
async def test_link_is_symmetric_and_visible_on_both_cards(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    original, copy = catalog["bosch_new"], catalog["denso_new"]
    await mark_analog(client, admin_headers, copy)
    assert (await link(client, admin_headers, original, copy)).status_code == 204

    original_card = await card(client, original)
    copy_card = await card(client, copy)
    assert [a["id"] for a in original_card["analogs"]] == [copy]
    assert [a["id"] for a in copy_card["analogs"]] == [original]
    assert original_card["analogs_count"] == 1
    assert copy_card["is_analog"] is True
    assert original_card["is_analog"] is False


async def test_link_is_idempotent_and_pair_is_stored_once(
    app: FastAPI,
    client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    first, second = catalog["bosch_new"], catalog["denso_new"]
    assert (await link(client, admin_headers, first, second)).status_code == 204
    assert (await link(client, admin_headers, second, first)).status_code == 204  # с другой стороны
    assert (await link(client, admin_headers, first, second)).status_code == 204  # повтор
    async with app.state.resources.engine.connect() as conn:
        rows = (
            await conn.execute(text("SELECT injector_id, analog_id FROM injector_analogs"))
        ).all()
    assert rows == [(min(first, second), max(first, second))]  # одна строка, меньший id первым


async def test_unlink_works_from_either_side(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    first, second = catalog["bosch_new"], catalog["denso_new"]
    await link(client, admin_headers, first, second)
    gone = await client.delete(f"{ADMIN}/injectors/{second}/analogs/{first}", headers=admin_headers)
    assert gone.status_code == 204
    assert (await card(client, first))["analogs"] == []
    assert (await card(client, second))["analogs"] == []
    again = await client.delete(
        f"{ADMIN}/injectors/{second}/analogs/{first}", headers=admin_headers
    )
    assert again.status_code == 204  # повтор безопасен


async def test_link_validation(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    item = catalog["bosch_new"]
    assert (await link(client, admin_headers, item, item)).status_code == 422
    assert (await link(client, admin_headers, item, 99999)).status_code == 404
    assert (await link(client, admin_headers, 99999, item)).status_code == 404


async def test_only_products_of_the_same_class_can_be_linked(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    tnvd = await make_class(client, admin_headers)
    type_ = await make_item(client, admin_headers, "types", "Рядный", tnvd["id"])
    maker = await make_item(client, admin_headers, "manufacturers", "Zexel", tnvd["id"])
    pump = await client.post(
        f"{ADMIN}/injectors",
        json=new_injector(maker["id"], class_id=tnvd["id"], type_id=type_["id"], oem_number="TN-9"),
        headers=admin_headers,
    )
    assert pump.status_code == 201, pump.text
    response = await link(client, admin_headers, catalog["bosch_new"], pump.json()["id"])
    assert response.status_code == 422
    assert "того же класса" in response.json()["detail"]


# ------------------------------------------------------------------------------------ карточка и список
async def test_card_lists_originals_before_analogs_and_hides_inactive(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    main = catalog["bosch_new"]
    copy, original = catalog["denso_new"], catalog["bosch_reman"]
    await mark_analog(client, admin_headers, copy)
    await link(client, admin_headers, main, copy)
    await link(client, admin_headers, main, original)
    await link(client, admin_headers, main, catalog["hidden"])  # скрытый товар

    related = (await card(client, main))["analogs"]
    assert [a["id"] for a in related] == [original, copy]  # сначала оригинал, потом аналог
    assert catalog["hidden"] not in {a["id"] for a in related}  # покупателю скрытый не виден
    assert related[0]["is_analog"] is False
    assert related[1]["is_analog"] is True


async def test_list_items_expose_analog_flag_and_count(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    await mark_analog(client, admin_headers, catalog["denso_new"])
    await link(client, admin_headers, catalog["bosch_new"], catalog["denso_new"])
    items = {i["id"]: i for i in (await client.get("/catalog/injectors")).json()["items"]}
    assert items[catalog["bosch_new"]]["analogs_count"] == 1
    assert items[catalog["denso_new"]]["analogs_count"] == 1
    assert items[catalog["denso_new"]]["is_analog"] is True
    assert items[catalog["bosch_reman"]]["analogs_count"] == 0


async def test_link_resets_the_cached_card(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    main = catalog["bosch_new"]
    assert (await card(client, main))["analogs"] == []  # прогрев кэша
    await link(client, admin_headers, main, catalog["denso_new"])
    assert len((await card(client, main))["analogs"]) == 1  # версия кэша сброшена


async def test_analog_card_does_not_show_itself(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    await link(client, admin_headers, catalog["bosch_new"], catalog["denso_new"])
    related = (await card(client, catalog["denso_new"]))["analogs"]
    assert catalog["denso_new"] not in {a["id"] for a in related}


# ------------------------------------------------------------------------------------ админка
async def test_admin_lists_all_linked_products_including_hidden(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    main = catalog["bosch_new"]
    await link(client, admin_headers, main, catalog["denso_new"])
    await link(client, admin_headers, main, catalog["hidden"])
    listed = (await client.get(f"{ADMIN}/injectors/{main}/analogs", headers=admin_headers)).json()
    assert {a["id"] for a in listed} == {catalog["denso_new"], catalog["hidden"]}
    hidden = next(a for a in listed if a["id"] == catalog["hidden"])
    assert hidden["is_active"] is False
    assert hidden["manufacturer"]["slug"] == "bosch"
    missing = await client.get(f"{ADMIN}/injectors/99999/analogs", headers=admin_headers)
    assert missing.status_code == 404


async def test_is_analog_flag_is_set_on_create_and_changed_by_patch(
    client: httpx.AsyncClient, admin_headers: dict[str, str], catalog: dict[str, int]
) -> None:
    maker = (await client.get("/catalog/manufacturers")).json()[0]["id"]
    created = await client.post(
        f"{ADMIN}/injectors",
        json=new_injector(maker, oem_number="AN-1", is_analog=True),
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    assert created.json()["is_analog"] is True
    new_id = created.json()["id"]
    await mark_analog(client, admin_headers, new_id, False)
    assert (await card(client, new_id))["is_analog"] is False


async def test_analog_endpoints_require_admin(
    client: httpx.AsyncClient,
    customer_headers: dict[str, str],
    master_headers: dict[str, str],
    catalog: dict[str, int],
) -> None:
    first, second = catalog["bosch_new"], catalog["denso_new"]
    for headers in (customer_headers, master_headers, {}):
        assert (await link(client, headers, first, second)).status_code in (401, 403)
        gone = await client.delete(f"{ADMIN}/injectors/{first}/analogs/{second}", headers=headers)
        assert gone.status_code in (401, 403)
        listed = await client.get(f"{ADMIN}/injectors/{first}/analogs", headers=headers)
        assert listed.status_code in (401, 403)
