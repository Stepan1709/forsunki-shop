"""Заказ и оплата через api: деньги и остатки учтены ровно один раз, покупатель получает письма."""

import time

import httpx
from conftest import STUB, ApiCustomer, wait_for


def test_successful_payment_is_counted_once(customer: ApiCustomer, stub_api_key: str) -> None:
    before = customer.stock()
    order = customer.place_order(2)
    assert order["status"] == "PENDING_PAYMENT"
    assert customer.stock() == before - 2, "остаток не зарезервирован"

    pay_url = customer.pay_url(order["id"])
    assert "Оплатить" in httpx.get(pay_url, timeout=15).text
    httpx.post(f"{pay_url}/confirm", follow_redirects=True, timeout=15)
    wait_for("статус PAID", lambda: customer.status(order["id"]) == "PAID")
    assert customer.payment(order["id"])["status"] == "SUCCEEDED"

    # Провайдер присылает тот же webhook второй раз.
    resend = httpx.post(
        f"{STUB}/payments/{pay_url.rsplit('/', 1)[1]}/webhook/resend",
        headers={"Authorization": f"Bearer {stub_api_key}"},
        timeout=15,
    )
    assert resend.json()["delivered"]
    wait_for("письмо об оплате", lambda: customer.mails("оплачен"))
    time.sleep(1)  # лишнее письмо или повторное списание успели бы появиться
    assert customer.status(order["id"]) == "PAID"
    assert customer.stock() == before - 2
    assert len(customer.mails("оплачен")) == 1


def test_declined_payment_returns_stock(customer: ApiCustomer) -> None:
    before = customer.stock()
    order = customer.place_order(1)
    assert customer.stock() == before - 1
    httpx.post(f"{customer.pay_url(order['id'])}/decline", follow_redirects=True, timeout=15)
    wait_for("статус PAYMENT_FAILED", lambda: customer.status(order["id"]) == "PAYMENT_FAILED")
    assert customer.stock() == before, "товар не вернулся на склад"
    wait_for("письмо об отказе платежа", lambda: customer.mails("оплата не прошла"))
