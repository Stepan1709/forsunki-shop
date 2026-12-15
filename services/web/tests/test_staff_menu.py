"""Меню сотрудника в шапке: «Управление» у администратора, «Работа» у мастера, выпадающий список, мобильное меню."""

import re

import httpx

from tests.conftest import csrf_of
from tests.fake_api import FakeApi
from tests.test_cash_orders import _seed_order

ADMIN_LINKS = (
    "/admin/repair",
    "/admin/orders",
    "/admin/products",
    "/admin/services",
    "/admin/extensions",
    "/admin/about",
    "/admin/stats",
)


def header(page: str) -> str:
    return page.split("</header>")[0]


def desktop_nav(page: str) -> str:
    """Основное меню шапки на широких экранах (до блока с корзиной и профилем)."""
    return page.split('aria-label="Основное меню"', 1)[1].split("</nav>", 1)[0]


def menu(page: str) -> str:
    found = re.search(r"<details[^>]*data-staff-menu.*?</details>", page, re.S)
    assert found, "в шапке нет меню сотрудника"
    return found.group(0)


# ------------------------------------------------------------------------------------ администратор
async def test_admin_header_has_one_management_dropdown(admin: httpx.AsyncClient) -> None:
    page = (await admin.get("/")).text  # на главной ни один раздел не подсвечен
    nav = desktop_nav(page)
    for public in ("/shop", "/repair", "/about"):
        assert f'<a href="{public}" class="hover:text-brand-400">' in nav
    # В самой строке меню семь админских ссылок уже нет: они внутри выпадающего списка.
    outside = re.sub(r"<details.*?</details>", "", nav, flags=re.S)
    for link in ADMIN_LINKS:
        assert f'href="{link}"' not in outside, link
    assert nav.count("<details") == 1
    assert "Управление" in menu(page)


async def test_admin_dropdown_lists_all_sections_in_three_groups(admin: httpx.AsyncClient) -> None:
    box = menu((await admin.get("/shop")).text)
    for link in ADMIN_LINKS:
        assert f'href="{link}"' in box, link
    for group in ("Работа", "Каталог", "Сайт"):
        assert group in box
    work, catalog, site = box.index(">Работа<"), box.index(">Каталог<"), box.index(">Сайт<")
    assert work < box.index('href="/admin/orders"') < catalog
    assert catalog < box.index('href="/admin/services"') < site
    assert site < box.index('href="/admin/stats"')
    # «Услуги» стоит рядом с «Товарами», как договаривались.
    assert box.index('href="/admin/products"') < box.index('href="/admin/services"')


async def test_dropdown_is_a_details_element_that_works_without_javascript(
    admin: httpx.AsyncClient,
) -> None:
    box = menu((await admin.get("/shop")).text)
    assert box.startswith("<details")
    assert "<summary" in box
    assert "@keydown.escape.window" in box  # закрытие по Esc
    assert "@click.outside" in box  # закрытие по клику вне меню
    assert "aria-label=" in box


ACTIVE = re.compile(r"(?<![:\w-])text-brand-400")  # класс подсветки без префикса hover:


def button(box: str) -> str:
    """Кнопка меню (summary) без выпадающего списка."""
    return box.split('<div class="absolute')[0]


async def test_button_is_highlighted_only_inside_the_admin_area(admin: httpx.AsyncClient) -> None:
    outside = menu((await admin.get("/shop")).text)
    assert not ACTIVE.search(button(outside))
    assert "aria-current=page" not in outside
    inside = menu((await admin.get("/admin/services")).text)
    assert ACTIVE.search(button(inside))
    assert re.search(
        r'href="/admin/services"[^>]*aria-current=page', inside
    )  # текущий раздел отмечен
    assert not re.search(r'href="/admin/orders"[^>]*aria-current=page', inside)


async def test_mobile_menu_has_a_collapsible_management_group(admin: httpx.AsyncClient) -> None:
    page = (await admin.get("/shop")).text
    mobile = page.split('x-show="open"', 1)[1].split("</header>")[0]
    assert "<details" in mobile
    assert "Управление" in mobile
    for link in ADMIN_LINKS:
        assert f'href="{link}"' in mobile, link
    assert "open>" not in mobile.split("<summary")[0]  # вне админки группа свёрнута


async def test_mobile_group_is_open_on_admin_pages(admin: httpx.AsyncClient) -> None:
    page = (await admin.get("/admin/services")).text
    mobile = page.split('x-show="open"', 1)[1]
    assert re.search(r"<details[^>]*\bopen\b", mobile)


# ------------------------------------------------------------------------------------ точка перехода
async def test_full_menu_starts_at_1024_px_and_hamburger_below(client: httpx.AsyncClient) -> None:
    head = header((await client.get("/shop")).text)
    assert 'lg:flex" aria-label="Основное меню"' in head
    assert 'class="hidden items-center gap-3 lg:flex"' in head
    assert 'class="rounded-lg p-2 lg:hidden"' in head
    assert " md:flex" not in head
    assert " md:hidden" not in head


# ------------------------------------------------------------------------------------ мастер
async def test_master_gets_a_work_menu_with_clients_and_orders(master: httpx.AsyncClient) -> None:
    page = (await master.get("/shop")).text
    box = menu(page)
    assert "Работа" in box
    assert "Управление" not in box
    assert 'href="/admin/repair"' in box
    assert 'href="/admin/orders"' in box
    for link in (
        "/admin/products",
        "/admin/services",
        "/admin/extensions",
        "/admin/about",
        "/admin/stats",
    ):
        assert f'href="{link}"' not in page, link
    assert ">Каталог<" not in box  # у мастера один список без заголовков групп


async def test_master_mobile_menu_has_the_work_group(master: httpx.AsyncClient) -> None:
    mobile = (await master.get("/shop")).text.split('x-show="open"', 1)[1].split("</header>")[0]
    assert "Работа" in mobile
    assert 'href="/admin/orders"' in mobile
    assert 'href="/admin/products"' not in mobile


# ------------------------------------------------------------------------------------ остальные
async def test_customers_and_guests_have_no_staff_menu(buyer: httpx.AsyncClient) -> None:
    page = (await buyer.get("/shop")).text
    assert "data-staff-menu" not in page
    assert "Управление" not in page


async def test_guest_has_no_staff_menu(client: httpx.AsyncClient) -> None:
    page = (await client.get("/shop")).text
    assert "data-staff-menu" not in page


# ------------------------------------------------------------------------------------ заказы у мастера
async def test_master_can_open_orders_and_use_the_actions(
    master: httpx.AsyncClient, api: FakeApi
) -> None:
    order_id = _seed_order(api, "cash")
    listing = await master.get("/admin/orders")
    assert listing.status_code == 200
    page = (await master.get(f"/admin/orders/{order_id}")).text
    assert f'action="/admin/orders/{order_id}/confirm-payment"' in page
    assert f'action="/admin/orders/{order_id}/extend"' in page
    token = csrf_of(page)
    confirmed = await master.post(
        f"/admin/orders/{order_id}/confirm-payment", data={"csrf_token": token}
    )
    assert confirmed.status_code == 303
    assert api.called("POST", f"/admin/orders/{order_id}/confirm-payment")


async def test_customer_still_cannot_open_orders(buyer: httpx.AsyncClient, api: FakeApi) -> None:
    assert (await buyer.get("/admin/orders")).status_code == 403
    assert not api.called("GET", "/admin/orders")
