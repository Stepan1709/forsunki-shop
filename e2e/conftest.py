"""Общее для сквозных тестов: адреса стека и действия покупателя.

Тесты ходят по HTTP на уже запущенный стек (`make up` или `make prod-up`) и ничего не знают о коде сервисов. Каждый
запуск создаёт своих пользователей, поэтому повторять его можно сколько угодно раз.
"""

import os
import re
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest

# Адрес сайта: по умолчанию dev (make e2e); для prod на этой машине https://localhost (make prod-e2e).
WEB = os.environ.get("WEB_URL", "http://localhost:8000")
VERIFY_TLS = (
    os.environ.get("E2E_VERIFY_TLS", "1") != "0"
)  # самоподписанный сертификат локального prod
API = "http://localhost:8001"
STUB = "http://localhost:8002"
# У prod на этой машине свой ящик, чтобы оба стека могли работать рядом.
MAILPIT = f"http://localhost:{8026 if WEB.startswith('https') else 8025}"
PASSWORD = "e2e-pass-12345"  # одноразовые пользователи
SECRETS = Path(__file__).resolve().parent.parent / "deploy" / "secrets" / "dev"
HTMX = {"HX-Request": "true"}


def wait_for[T](description: str, check: Callable[[], T], timeout: float = 40.0) -> T:
    """Ждёт непустой результат: письма, платежи и webhook'и обрабатываются в фоне."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if value := check():
            return value
        time.sleep(0.5)
    pytest.fail(f"не дождались: {description}")


def reachable(url: str) -> bool:
    try:
        return httpx.get(url, timeout=3).status_code < 500
    except httpx.HTTPError:
        return False


def mails_to(email: str, subject: str) -> list[dict[str, Any]]:
    found = httpx.get(f"{MAILPIT}/api/v1/messages", timeout=15).json()["messages"]
    return [
        m for m in found if subject in m["Subject"] and any(t["Address"] == email for t in m["To"])
    ]


def letter_text(letter: dict[str, Any]) -> str:
    return str(httpx.get(f"{MAILPIT}/api/v1/message/{letter['ID']}", timeout=15).json()["Text"])


def code_from_mail(email: str) -> str:
    """Код подтверждения почты из темы письма."""
    [letter] = wait_for("письмо с кодом", lambda: mails_to(email, "код подтверждения"))
    return str(letter["Subject"])[:4]


# ------------------------------------------------------------------------------------ покупатель через api
@dataclass
class ApiCustomer:
    client: httpx.Client
    email: str
    item_id: int

    def stock(self) -> int:
        # Остаток в кэше каталога приблизительный: сбрасываем кэш для точной проверки.
        self.client.post("/debug/cache/reset").raise_for_status()
        return int(self.client.get(f"/catalog/injectors/{self.item_id}").json()["stock"])

    def place_order(self, quantity: int) -> dict[str, Any]:
        self.client.put(
            f"/cart/items/{self.item_id}", json={"quantity": quantity}
        ).raise_for_status()
        response = self.client.post("/orders", headers={"Idempotency-Key": str(uuid.uuid4())})
        assert response.status_code == 201, response.text
        order: dict[str, Any] = response.json()
        return order

    def status(self, order_id: str) -> str:
        return str(self.client.get(f"/orders/{order_id}").json()["status"])

    def payment(self, order_id: str) -> dict[str, Any]:
        payment: dict[str, Any] = self.client.get(f"/orders/{order_id}/payment").json()
        return payment

    def pay_url(self, order_id: str) -> str:
        def ready() -> str:
            payment = self.payment(order_id)
            return str(payment["pay_url"]) if payment["status"] == "PENDING" else ""

        return wait_for("ссылка на оплату", ready)

    def mails(self, subject: str) -> list[dict[str, Any]]:
        return mails_to(self.email, subject)


@pytest.fixture
def customer() -> Iterator[ApiCustomer]:
    """Новый покупатель, вошедший через api, и товар, которого есть хотя бы три штуки."""
    with httpx.Client(base_url=API, timeout=15) as client:
        email = f"e2e-{uuid.uuid4().hex[:10]}@example.com"
        client.post(
            "/auth/register", json={"email": email, "password": PASSWORD, "consent": True}
        ).raise_for_status()
        login = client.post("/auth/login", json={"email": email, "password": PASSWORD})
        client.headers["Authorization"] = (
            f"Bearer {login.raise_for_status().json()['access_token']}"
        )
        client.post("/auth/email/verify", json={"code": code_from_mail(email)}).raise_for_status()
        listing = client.get("/catalog/injectors", params={"limit": 50}).json()["items"]
        item = next((i for i in listing if i["stock"] >= 3), None)
        assert item is not None, "в каталоге нет товара с остатком >= 3 (выполните make seed)"
        yield ApiCustomer(client, email, item["id"])


@pytest.fixture(scope="session")
def stub_api_key() -> str:
    return (SECRETS / "payment_api_key").read_text().strip()


# ------------------------------------------------------------------------------------ покупатель на сайте
def csrf(html: str) -> str:
    found = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert found, "на странице нет csrf_token"
    return found.group(1)


@dataclass
class SiteVisitor:
    client: httpx.Client
    email: str
    registration: httpx.Response
    order_path: str = field(default="")

    @property
    def order_number(self) -> str:
        return self.order_path.rsplit("/", 1)[1][:8].upper()

    def order_panel(self) -> str:
        """Блок статуса, который страница заказа сама обновляет раз в несколько секунд."""
        return self.client.get(f"{self.order_path}/status", headers=HTMX).text


def register(client: httpx.Client) -> SiteVisitor:
    """Регистрация на сайте; после неё покупатель сразу вошёл."""
    email = f"web-{uuid.uuid4().hex[:10]}@example.com"
    response = client.post(
        "/register",
        data={
            "email": email,
            "password": PASSWORD,
            "password2": PASSWORD,
            "consent": "on",  # галочка согласия на обработку персональных данных
            "csrf_token": csrf(client.get("/register").text),
        },
    )
    assert response.status_code == 303, f"регистрация не удалась: {response.status_code}"
    return SiteVisitor(client, email, response)


@pytest.fixture
def visitor() -> Iterator[SiteVisitor]:
    with httpx.Client(base_url=WEB, timeout=15, verify=VERIFY_TLS) as client:
        yield register(client)


@pytest.fixture(scope="session")
def buyer() -> Iterator[SiteVisitor]:
    """Покупатель с оплаченным на сайте заказом. Один на запуск: его же трассу ищет проверка наблюдаемости."""
    with httpx.Client(base_url=WEB, timeout=15, verify=VERIFY_TLS) as client:
        visitor = register(client)
        buy(visitor)
        yield visitor


def buy(visitor: SiteVisitor) -> None:
    """Магазин -> карточка -> корзина -> заказ -> оплата на странице провайдера."""
    client = visitor.client
    shop = client.get("/shop", params={"condition": "new"})
    paths = list(dict.fromkeys(re.findall(r'href="(/shop/[^"/?#]+-\d+)"', shop.text)))
    assert paths, "в магазине нет товаров (выполните make seed)"
    # Первый товар в наличии: часть каталога могли распродать предыдущие запуски.
    cards = ((path.rpartition("-")[2], client.get(path).text) for path in paths)
    chosen, card = next(((i, page) for i, page in cards if "В корзину" in page), ("", ""))
    assert chosen, "в первых товарах каталога нет остатка (make seed COUNT=2000)"
    token = csrf(card)

    added = client.post(
        "/cart/add",
        data={"injector_id": chosen, "quantity": "1"},
        headers={**HTMX, "X-CSRF-Token": token},
    )
    assert "Добавлено в корзину" in added.text
    assert "Подтвердить почту" in client.get("/cart").text, "заказ доступен без подтверждения почты"
    confirmed = client.post(
        "/verify-email",
        data={"csrf_token": token, "code": code_from_mail(visitor.email), "next": "/cart"},
    )
    assert confirmed.headers.get("location") == "/cart", confirmed.text
    key = re.search(r'name="idem" value="([^"]+)"', client.get("/cart").text)
    assert key, "в корзине нет формы оформления"

    form = {"csrf_token": token, "idem": key.group(1)}
    first = client.post("/checkout", data=form)
    assert first.status_code == 303, f"заказ не оформлен: {first.status_code}"
    visitor.order_path = first.headers["location"]
    assert visitor.order_path.startswith("/orders/")
    # Двойное нажатие кнопки: второй заказ появиться не должен.
    again = client.post("/checkout", data=form)
    assert again.status_code != 303 or again.headers["location"] == visitor.order_path

    def pay_link() -> str:
        found = re.search(r'href="(http[^"]*/pay/[^"]+)"', visitor.order_panel())
        return found.group(1) if found else ""

    pay_url = wait_for("кнопка оплаты на странице заказа", pay_link)
    httpx.post(f"{pay_url}/confirm", follow_redirects=True, timeout=15, verify=VERIFY_TLS)
    wait_for("заказ «Оплачен»", lambda: "Оплачен" in visitor.order_panel())
