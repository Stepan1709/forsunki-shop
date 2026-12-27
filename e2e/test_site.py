"""Путь покупателя на сайте, как в браузере. Эти же тесты проверяют prod-конфигурацию за nginx (make prod-e2e)."""

import httpx
import pytest
from conftest import VERIFY_TLS, WEB, SiteVisitor, csrf


def test_session_cookie_holds_only_random_id(visitor: SiteVisitor) -> None:
    cookie = visitor.client.cookies["sid"]
    assert "." not in cookie, "похоже на токен, а не на случайный id"
    assert "eyJ" not in cookie


@pytest.mark.skipif(not WEB.startswith("https"), reason="проверка prod: сайт открыт без TLS")
def test_https_protection(visitor: SiteVisitor) -> None:
    set_cookie = visitor.registration.headers["set-cookie"]
    assert "Secure" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "max-age" in visitor.client.get("/").headers["strict-transport-security"]
    # Вход нельзя показать внутри чужой страницы, публичные страницы может открыть только Метрика.
    login = visitor.client.get("/login").headers
    assert login["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in login["content-security-policy"]
    home = visitor.client.get("/").headers
    assert "x-frame-options" not in home
    assert "frame-ancestors 'self' https://metrika.yandex.ru" in home["content-security-policy"]
    for path in ("/metrics", "/health/ready"):
        assert visitor.client.get(path).status_code == 404, f"{path} доступен снаружи"


def test_home_opens_for_guest() -> None:
    home = httpx.get(WEB, timeout=15, verify=VERIFY_TLS)
    assert home.status_code == 200
    assert "Перейти в магазин" in home.text


def test_search_engines_are_not_let_in_by_default() -> None:
    with httpx.Client(base_url=WEB, timeout=15, verify=VERIFY_TLS) as client:
        assert '<meta name="robots" content="noindex, nofollow">' in client.get("/").text
        assert client.get("/robots.txt").text.startswith("User-agent: *")
        # Адрес со слэшем ведёт на основной и не уводит с https.
        redirect = client.get("/shop/")
        assert (redirect.status_code, redirect.headers["location"]) == (301, "/shop")


def test_purchase_ends_with_paid_order_in_profile(buyer: SiteVisitor) -> None:
    assert "hx-trigger" not in buyer.order_panel(), "после оплаты страница продолжает опрос"
    profile = buyer.client.get("/profile").text
    assert buyer.order_number in profile
    assert "Оплачен" in profile


def test_logout_closes_session(visitor: SiteVisitor) -> None:
    profile = visitor.client.get("/profile")
    assert profile.status_code == 200
    visitor.client.post("/logout", data={"csrf_token": csrf(profile.text)})
    assert visitor.client.get("/profile").status_code == 303
