"""Подмена бэкенда `api` на уровне HTTP: сайт делает настоящие запросы httpx, ответы собирает эта заглушка.

Она хранит состояние (корзина, заказы), считает вызовы и запоминает заголовки, чтобы тесты могли проверить, что
сайт передал токен, Idempotency-Key и X-Request-ID.
"""

import json
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import httpx

from app.shop_profile import HOME_DEFAULTS

USERS = {
    "buyer@example.com": ("pass-12345", "customer"),
    "admin@example.com": ("pass-12345", "admin"),
    "master@example.com": ("pass-12345", "master"),
}

ABOUT: dict[str, Any] = {
    "shop": {"slug": "about_shop", "title": "О магазине", "body": "Первый абзац.\n\nВторой абзац."},
    "repair": {"slug": "about_repair", "title": "Сервис ремонта", "body": "Ремонтируем ТНВД."},
    "faq": [
        {"id": 1, "question": "Как оплатить заказ?", "answer": "На странице оплаты."},
        {"id": 2, "question": "Ремонтируете ТНВД?", "answer": "Да.\n\nЗвоните."},
    ],
    "photos": [
        {"id": 7, "url": "http://s3.test/about/7.jpg", "caption": "Стенд"},
        {"id": 8, "url": "http://s3.test/about/8.jpg", "caption": ""},
    ],
}

CAR_PARTS: dict[str, Any] = {
    "engine_id": 1,
    "engine_name": "BMW N47 2.0d",
    "several_injectors": True,
    "parts": [
        {
            "kind": "injector",
            "manufacturer": "Bosch",
            "part_number": "0 445 110 382",
            "other_numbers": ["0445110478"],
            "fits_note": "до 05.2010 <b>",
            "for_model": True,
            "is_original": True,
            "replaced_by": None,
            "for_part": None,
            "oe_numbers": [{"brand": "BMW", "number": "13537810702"}],
            "products": [
                {"id": 1, "title": "Т", "condition": "new", "price_kopecks": 4500000, "stock": 3}
            ],
        },
        {
            "kind": "high_pressure_pump",
            "manufacturer": "Bosch",
            "part_number": "0445010506",
            "other_numbers": [],
            "fits_note": None,
            "for_model": False,
            "is_original": True,
            "replaced_by": None,
            "for_part": None,
            "oe_numbers": [],
            "products": [],
        },
    ],
}
_REVIEWED = {
    "engine_id": 1,
    "engine_name": "BMW N57 3.0d",
    "confidence": "low",
    "review": None,
    "note": "источники спорят <i>",
    "source_url": "https://example.com/a",
}
_PART = {
    **_REVIEWED,
    "id": 11,
    "kind": "injector",
    "manufacturer": "Bosch",
    "part_number": "0445116024",
    "fits_note": None,
    "source_url_2": None,
}
KNOWLEDGE: dict[str, Any] = {
    "parts": [
        _PART,
        {**_PART, "id": 12, "part_number": "0445110595", "review": "confirmed"},
        {**_PART, "id": 13, "part_number": "0445110001", "review": "hidden", "confidence": "high"},
    ],
    "links": [{**_REVIEWED, "id": 21, "vehicle": "Komatsu WA380-6", "trade_name": ""}],
}
VEHICLE_MODELS = {
    "BMW": [
        {
            "id": 5,
            "title": "3 Series E90",
            "search": "3 series e90 серия",
            "year_from": 2005,
            "year_to": 2012,
        },
        {"id": 6, "title": "X5 F15", "search": "x5 f15 х5", "year_from": 2013, "year_to": None},
        {
            "id": 8,
            "title": "Transporter / Multivan / California T5",
            "search": "transporter транспортер",
            "year_from": 2003,
            "year_to": 2015,
        },
    ],
    "Komatsu": [
        {"id": 7, "title": "PC200-8", "search": "pc200-8", "year_from": None, "year_to": None}
    ],
}
MAKE_WORDS = {"BMW": "бмв", "Komatsu": "комацу"}
MODEL_ENGINES = {
    5: [
        {"id": 1, "name": "BMW N47 2.0d", "trade_names": ["318d", "320d", "325d", "330d"]},
        {"id": 2, "name": "BMW N57 3.0d", "trade_names": []},
    ],
    6: [{"id": 2, "name": "BMW N57 3.0d", "trade_names": ["30d"]}],
    7: [],
}

CLIENT_ID = "11111111-1111-4111-8111-111111111111"
JOB_ID = "22222222-2222-4222-8222-222222222222"
REQUEST_NEW = "33333333-3333-4333-8333-333333333333"
REQUEST_TAKEN = "44444444-4444-4444-8444-444444444444"
REQUEST_PART = "77777777-7777-4777-8777-777777777777"  # заявка на товар (новая)
REQUEST_BUSY = "55555555-5555-4555-8555-555555555555"  # api отвечает 409 на приём и отклонение
JOB_CLOSED = "66666666-6666-4666-8666-666666666666"  # ремонт уже закрыт: complete и cancel дают 409


def client_item(**extra: Any) -> dict[str, Any]:
    return {
        "id": CLIENT_ID,
        "name": "Иван Петров",
        "phone": "8 916 123-45-67",
        "email": "ivan@example.com",
        "source": "site_request",
        "source_note": "визитка",
        "has_account": True,
        "jobs_count": 1,
        "last_job": {
            "id": JOB_ID,
            "vehicle": "Mercedes Sprinter",
            "status": "IN_PROGRESS",
            "created_at": "2026-11-20T10:00:00+00:00",
        },
        "created_at": "2026-11-20T10:00:00+00:00",
        **extra,
    }


def job_item(**extra: Any) -> dict[str, Any]:
    return {
        "id": JOB_ID,
        "client_id": CLIENT_ID,
        "repair_request_id": REQUEST_TAKEN,
        "status": "IN_PROGRESS",
        "vehicle": "Mercedes Sprinter",
        "injector": "Bosch 0445110183",
        "problem": "Не заводится <b>на холодную</b>",
        "works_description": None,
        "price_kopecks": None,
        "cancel_reason": None,
        "cancel_comment": None,
        "created_at": "2026-11-20T10:00:00+00:00",
        "updated_at": "2026-11-20T10:00:00+00:00",
        "closed_at": None,
        **extra,
    }


def request_item(request_id: str, status: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": request_id,
        "status": status,
        "kind": "repair",
        "quantity": None,
        "injector_id": None,
        "part_article": None,
        "part_manufacturer": None,
        "part_name": None,
        "name": "Пётр Сидоров",
        "phone": "8 903 000-11-22",
        "email": None,
        "vehicle": "Toyota Hilux",
        "injector": None,
        "description": "Течёт форсунка",
        "created_at": "2026-11-21T09:00:00+00:00",
        "job_id": JOB_ID if status != "NEW" else None,
        "client_id": CLIENT_ID if status != "NEW" else None,
        **extra,
    }


# Справочники, которые api отдаёт в фильтры и формы (id и slug как после миграции).
DICT_CLASSES = [
    {"id": 1, "name": "Форсунки", "slug": "injectors"},
    {"id": 2, "name": "ТНВД", "slug": "tnvd"},
]
DICT_TYPES = [
    {"id": 1, "name": "Common Rail", "slug": "common_rail"},
    {"id": 2, "name": "Насос-форсунка", "slug": "pump_injector"},
]
DICT_ACTUATORS = [
    {"id": 1, "name": "Электромагнитная", "slug": "electromagnetic"},
    {"id": 2, "name": "Пьезо", "slug": "piezo"},
]

INJECTORS: dict[int, dict[str, Any]] = {
    1: {
        "id": 1,
        "oem_number": "0 445 110 183",
        "title": "Форсунка Bosch 0445110183",
        "product_class": {"id": 1, "name": "Форсунки", "slug": "injectors"},
        "manufacturer": {"id": 1, "name": "Bosch", "slug": "bosch"},
        "type": {"id": 1, "name": "Common Rail", "slug": "common_rail"},
        "condition": "new",
        "actuator": {"id": 2, "name": "Пьезо", "slug": "piezo"},
        "price_kopecks": 4_500_000,
        "cash_price_kopecks": 4_300_000,
        "stock": 5,
        "image_url": None,
        "images": [],
        "is_new": False,
        "is_analog": False,
        "analogs_count": 0,
        "analogs": [],
        "vehicle_categories": [{"id": 1, "name": "Легковые"}],
        "description": "Для Mercedes OM651",
        "engines": [{"id": 1, "name": "Mercedes-Benz OM651 2.1 CDI"}],
        "is_active": True,
    },
    2: {
        "id": 2,
        "oem_number": "095000-5550",
        "title": "Форсунка Denso <b>095000</b>",
        "product_class": {"id": 1, "name": "Форсунки", "slug": "injectors"},
        "manufacturer": {"id": 2, "name": "Denso", "slug": "denso"},
        "type": {"id": 1, "name": "Common Rail", "slug": "common_rail"},
        "condition": "remanufactured",
        "is_analog": False,
        "analogs_count": 0,
        "analogs": [],
        "price_kopecks": 2_700_000,
        "cash_price_kopecks": None,
        "stock": 0,
        "image_url": "http://s3.test/img.jpg",
        "images": [
            {"id": 11, "url": "http://s3.test/img.jpg"},
            {"id": 12, "url": "http://s3.test/img2.jpg?sig=a&x=1"},
        ],
        "description": "",
        "engines": [],
        "is_active": False,
    },
}


def cash_price(item: dict[str, Any]) -> int:
    """Цена при получении; без отдельной цены платят обычную (как в api)."""
    return int(item.get("cash_price_kopecks") or item["price_kopecks"])


@dataclass
class Call:
    method: str
    path: str
    headers: dict[str, str]
    json: Any
    params: dict[str, str]
    # все значения параметров, в том числе повторяющихся (?vehicle=1&vehicle=2); params хранит только последнее
    multi_params: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class FakeApi:
    calls: list[Call] = field(default_factory=list)
    carts: dict[str, dict[int, int]] = field(default_factory=dict)
    orders: dict[str, dict[str, Any]] = field(default_factory=dict)
    order_status: str = "PENDING_PAYMENT"
    payment: dict[str, Any] = field(
        default_factory=lambda: {"status": "PENDING", "pay_url": "http://pay.test/p1"}
    )
    # access-токены, которые api «уже не принимает» (истекли)
    expired_access: set[str] = field(default_factory=set)
    refresh_valid: bool = True
    # Подтверждение почты: кто ещё не подтвердил и ошибка, которой api отвечает на любые действия с кодом.
    email_confirmation: bool = True
    unverified: set[str] = field(default_factory=set)
    code_error: tuple[int, str] | None = None
    reset_error: tuple[int, str] | None = None  # ответ на запрос ссылки для нового пароля
    refresh_count: int = 0
    # api отвечает «достигнут лимит изображений» на загрузку (проверка сообщения и остановки загрузки)
    image_limit_reached: bool = False
    # настройки сайта (способы оплаты), которые api отдаёт корзине и админке
    settings: dict[str, bool] = field(
        default_factory=lambda: {"online_payment_enabled": True, "cash_payment_enabled": True}
    )
    # данные сайта (название, контакты, реквизиты) и услуги ремонта, которые api отдаёт сайту и админке
    shop: dict[str, str] = field(
        default_factory=lambda: {
            "shop_name": "Forsunki",
            "shop_phone": "+7 000 000-00-00",
            "shop_email": "repair@forsunki.local",
            "shop_address": "г. Москва, ул. Примерная, 1 (мастерская)",
            "shop_hours": "Пн-Сб, 9:00-19:00",
            "owner_name": "",
            "owner_tax_id": "",
            **HOME_DEFAULTS,
        }
    )
    services: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {
                "id": 1,
                "title": "Диагностика форсунок на стенде",
                "price": "от 1 500 ₽",
                "position": 1,
            },
            {"id": 2, "title": "Ремонт ТНВД", "price": "от 8 000 ₽", "position": 2},
        ]
    )
    # что api отдаёт на GET /catalog/new (блок «Новинки» в магазине)
    new_items: list[dict[str, Any]] = field(default_factory=list)
    # типы техники, которые api отдаёт в фильтр магазина и в форму товара
    vehicle_categories: list[dict[str, Any]] = field(
        default_factory=lambda: [{"id": 1, "name": "Легковые"}, {"id": 2, "name": "Грузовые"}]
    )
    # связанные товары, которые api отдаёт админке на GET /admin/catalog/injectors/{id}/analogs
    analog_links: list[dict[str, Any]] = field(default_factory=list)
    # автомобили пользователя (ответ api на GET /garage) и двигатели справочника для автодополнения
    garage: list[dict[str, Any]] = field(default_factory=list)
    known_numbers: list[dict[str, Any]] = field(default_factory=list)
    engines: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {"id": 1, "name": "Mercedes-Benz OM651 2.1 CDI"},
            {"id": 2, "name": "VW CBAB 2.0 TDI CR"},
        ]
    )
    profile: dict[str, str | None] = field(default_factory=lambda: {"name": None, "phone": None})
    contacts: list[dict[str, Any]] = field(default_factory=list)  # подсказка для новой заявки
    down: bool = False
    telegram_broken: bool = False
    orders_bot: str | None = "shop_orders_bot"
    overrides: dict[str, Callable[[Call], httpx.Response]] = field(default_factory=dict)
    _tokens: dict[str, str] = field(default_factory=dict)  # access -> email
    _counter: int = 0

    # ------------------------------------------------------------------------------- вспомогательное
    def called(self, method: str, path: str) -> list[Call]:
        return [c for c in self.calls if c.method == method and c.path == path]

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _problem(self, status: int, detail: str, **extra: Any) -> httpx.Response:
        return httpx.Response(
            status,
            json={"title": "x", "status": status, "detail": detail, **extra},
            headers={"content-type": "application/problem+json"},
        )

    def _issue(self, email: str) -> dict[str, Any]:
        self._counter += 1
        access = f"access-{self._counter}-{email}"
        self._tokens[access] = email
        return {
            "access_token": access,
            "refresh_token": f"refresh-{self._counter}-{email}",
            "token_type": "bearer",
            "expires_in": 900,
        }

    def _user(self, call: Call) -> str | None:
        auth = call.headers.get("authorization", "")
        token = auth.removeprefix("Bearer ")
        if token in self.expired_access:
            return None
        return self._tokens.get(token)

    def _email(self, call: Call) -> httpx.Response:
        """Код подтверждения почты: верный 1234, после `code_error` api отвечает указанной ошибкой."""
        me = self._user(call)
        if me is None:
            return self._problem(401, "Требуется авторизация")
        if self.code_error is not None:
            return self._problem(*self.code_error)
        if call.path.endswith("/verify"):
            if call.json["code"] != "1234":
                return self._problem(422, "Неверный код. Осталось попыток: 4")
            self.unverified.discard(me)
        elif call.method == "PUT":
            new = call.json["email"]
            if new in USERS:
                return self._problem(409, "Пользователь с таким email уже существует")
            USERS[new] = USERS.pop(me)
            self.unverified = {new}
            self._tokens = {t: new if e == me else e for t, e in self._tokens.items()}
        return httpx.Response(204)

    # ------------------------------------------------------------------------------- обработчик
    def _handle(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("api down")
        body: Any = None
        if request.content and "json" in request.headers.get("content-type", ""):
            body = json.loads(request.content)
        call = Call(
            request.method,
            request.url.path,
            {k.lower(): v for k, v in request.headers.items()},
            body,
            dict(request.url.params),
        )
        for key, value in request.url.params.multi_items():
            call.multi_params.setdefault(key, []).append(value)
        self.calls.append(call)
        if call.path in self.overrides:
            return self.overrides[call.path](call)
        return self._route(call)

    def _route(self, call: Call) -> httpx.Response:
        m, p = call.method, call.path
        if (m, p) == ("POST", "/auth/login"):
            email = str(call.json["email"])
            known = USERS.get(email)
            if known is None or known[0] != call.json["password"]:
                return self._problem(401, "Неверный email или пароль")
            return httpx.Response(200, json=self._issue(email))
        if (m, p) == ("POST", "/auth/register"):
            if call.json["email"] in USERS:
                return self._problem(409, "Пользователь с таким email уже существует")
            if len(call.json["password"]) < 8:
                return self._problem(
                    422,
                    "Ошибка валидации",
                    errors=[{"loc": ["body", "password"], "msg": "слишком короткий", "type": "x"}],
                )
            USERS[call.json["email"]] = (call.json["password"], "customer")
            if self.email_confirmation:
                self.unverified.add(call.json["email"])
            return httpx.Response(201, json={"id": str(uuid.uuid4()), "email": call.json["email"]})
        if (m, p) == ("POST", "/auth/refresh"):
            self.refresh_count += 1
            if not self.refresh_valid:
                return self._problem(401, "Недействительный refresh-токен")
            email = str(call.json["refresh_token"]).split("-", 2)[2]
            return httpx.Response(200, json=self._issue(email))
        if (m, p) == ("POST", "/auth/logout"):
            return httpx.Response(204)
        if (m, p) == ("GET", "/users/me"):
            me = self._user(call)
            if me is None:
                return self._problem(401, "Требуется авторизация")
            return httpx.Response(
                200,
                json={
                    "id": "u-" + me,
                    "email": me,
                    "role": USERS[me][1],
                    "email_verified": me not in self.unverified,
                    **self.profile,
                },
            )
        if (m, p) == ("PATCH", "/users/me"):
            if call.json["phone"] == "плохой":
                error = {"loc": ["body", "phone"], "msg": "Телефон", "type": "x"}
                return self._problem(422, "Ошибка валидации", errors=[error])
            self.profile.update(call.json)
            return httpx.Response(200, json={})
        if p == "/auth/password/forgot":
            return self._problem(*self.reset_error) if self.reset_error else httpx.Response(204)
        if p == "/auth/password/reset":
            if len(call.json["password"]) < 8:
                return self._problem(422, "Ошибка валидации")
            if call.json["token"] != "good-key":
                return self._problem(409, "Ссылка устарела или уже использована. Запросите новую.")
            return httpx.Response(204)
        if p.startswith("/auth/email"):
            return self._email(call)
        if (m, p) == ("GET", "/vehicles/numbers"):
            return httpx.Response(200, json=self.known_numbers)
        if p.startswith("/vehicles/"):
            if self._user(call) is None:
                return self._problem(401, "Требуется авторизация")
            if p == "/vehicles/makes":
                return httpx.Response(
                    200,
                    json=[
                        {"name": m, "search": f"{m.lower()} {MAKE_WORDS[m]}"}
                        for m in VEHICLE_MODELS
                    ],
                )
            if p == "/vehicles/models":
                return httpx.Response(200, json=VEHICLE_MODELS.get(call.params["make"], []))
            return httpx.Response(200, json=MODEL_ENGINES[int(p.split("/")[3])])
        if (m, p) == ("GET", "/catalog/engines"):
            q = call.params.get("q", "").casefold()
            return httpx.Response(200, json=[e for e in self.engines if q in e["name"].casefold()])
        if p.startswith("/garage"):
            return self._garage(call)
        if (m, p) == ("GET", "/catalog/classes"):
            return httpx.Response(200, json=DICT_CLASSES)
        if (m, p) == ("GET", "/catalog/types"):
            return httpx.Response(200, json=DICT_TYPES)
        if (m, p) == ("GET", "/catalog/actuators"):
            return httpx.Response(200, json=DICT_ACTUATORS)
        if (m, p) == ("GET", "/catalog/vehicle-categories"):
            return httpx.Response(200, json=self.vehicle_categories)
        if (m, p) == ("GET", "/settings/shop"):
            return httpx.Response(200, json=self.shop)
        if (m, p) == ("GET", "/repair-services"):
            return httpx.Response(
                200, json=[{k: s[k] for k in ("id", "title", "price")} for s in self.services]
            )
        if (m, p) == ("GET", "/settings/public"):
            return httpx.Response(200, json=self.settings)
        if (m, p) == ("GET", "/catalog/sitemap"):
            active = [i for i in INJECTORS.values() if i["is_active"]]
            changed = "2026-12-20T10:00:00+00:00"
            return httpx.Response(
                200,
                json=[
                    {
                        "id": i["id"],
                        "oem_number": i["oem_number"],
                        "manufacturer_slug": i["manufacturer"]["slug"],
                        "updated_at": changed,
                    }
                    for i in active
                ],
            )
        if (m, p) == ("GET", "/catalog/new"):
            return httpx.Response(200, json=self.new_items)
        if (m, p) == ("GET", "/content/about"):
            return httpx.Response(200, json=ABOUT)
        if (m, p) == ("GET", "/health/live"):
            return httpx.Response(200, json={"status": "ok"})
        if (m, p) == ("GET", "/catalog/manufacturers"):
            return httpx.Response(
                200,
                json=[
                    {"id": 1, "name": "Bosch", "slug": "bosch"},
                    {"id": 2, "name": "Denso", "slug": "denso"},
                ],
            )
        if (m, p) == ("GET", "/catalog/injectors"):
            return self._catalog_list(call)
        if m == "GET" and (found := re.fullmatch(r"/catalog/injectors/(\d+)", p)):
            item = INJECTORS.get(int(found.group(1)))
            if item is None or not item["is_active"]:
                return self._problem(404, "Товар не найден")
            return httpx.Response(200, json=item)
        if (m, p) == ("POST", "/repair-requests"):
            if call.json.get("name") == "Бот":
                return self._problem(429, "Слишком много попыток, повторите позже")
            if not call.json.get("phone") and not call.json.get("email"):
                return self._problem(
                    422,
                    "Ошибка валидации",
                    errors=[
                        {"loc": ["body", "phone"], "msg": "Укажите телефон или email", "type": "x"}
                    ],
                )
            return httpx.Response(201, json={"id": str(uuid.uuid4()), "status": "NEW"})
        if (m, p) == ("POST", "/part-requests"):
            if call.json.get("name") == "Бот":
                return self._problem(429, "Слишком много попыток, повторите позже")
            if call.json.get("injector_id") == 2:  # товар снят с продажи
                return self._problem(404, "Товар не найден")
            return httpx.Response(201, json={"id": str(uuid.uuid4()), "status": "NEW"})
        # Дальше только для вошедших.
        user = self._user(call)
        if user is None:
            return self._problem(401, "Требуется авторизация")
        return self._authorized(call, user)

    def _catalog_list(self, call: Call) -> httpx.Response:
        items = [i for i in INJECTORS.values() if i["is_active"]]
        if call.params.get("manufacturer"):
            items = [i for i in items if i["manufacturer"]["slug"] == call.params["manufacturer"]]
        if call.params.get("cursor") == "bad":
            return self._problem(422, "Некорректный курсор")
        next_cursor = (
            "c2" if call.params.get("limit") == "1" and not call.params.get("cursor") else None
        )
        return httpx.Response(200, json={"items": items, "next_cursor": next_cursor})

    def _authorized(self, call: Call, email: str) -> httpx.Response:
        m, p = call.method, call.path
        cart = self.carts.setdefault(email, {})
        if (m, p) == ("GET", "/cart"):
            return httpx.Response(200, json=self._cart_out(cart))
        if m == "PUT" and (found := re.fullmatch(r"/cart/items/(\d+)", p)):
            injector_id = int(found.group(1))
            quantity = int(call.json["quantity"])
            item = INJECTORS.get(injector_id)
            if item is None or quantity > item["stock"]:
                return self._problem(409, "Недостаточно товара на складе")
            cart[injector_id] = quantity
            return httpx.Response(200, json=self._cart_out(cart))
        if m == "DELETE" and (found := re.fullmatch(r"/cart/items/(\d+)", p)):
            cart.pop(int(found.group(1)), None)
            return httpx.Response(204)
        if (m, p) == ("POST", "/orders"):
            if email in self.unverified:
                return self._problem(403, "Подтвердите почту")
            if not cart:
                return self._problem(409, "Корзина пуста")
            order_id = str(uuid.uuid5(uuid.NAMESPACE_URL, call.headers["idempotency-key"]))
            method = (call.json or {}).get("payment_method", "online")
            order = self._order(order_id, cart, method)
            self.orders[order_id] = order
            cart.clear()
            return httpx.Response(201, json=order)
        if (m, p) == ("GET", "/orders"):
            return httpx.Response(
                200, json={"items": list(self.orders.values()), "next_cursor": None}
            )
        if m == "GET" and (found := re.fullmatch(r"/orders/([0-9a-f-]+)", p)):
            known_order = self.orders.get(found.group(1))
            if known_order is None:
                return self._problem(404, "Заказ не найден")
            return httpx.Response(200, json={**known_order, "status": self.order_status})
        if m == "GET" and (found := re.fullmatch(r"/orders/([0-9a-f-]+)/payment", p)):
            return httpx.Response(200, json=self.payment)
        if m == "POST" and (found := re.fullmatch(r"/orders/([0-9a-f-]+)/cancel", p)):
            if self.order_status != "PENDING_PAYMENT":
                return self._problem(409, "Недопустимый переход")
            self.order_status = "CANCELLED"
            return httpx.Response(200, json=self.orders[found.group(1)])
        if p.startswith("/admin/repair-services"):
            return self._admin_services(call)
        if p.startswith("/telegram/"):
            return self._telegram(call, email)
        if p.startswith("/admin/vehicles"):
            return self._admin_vehicles(call, email)
        if p.startswith("/admin/settings"):
            return self._admin_settings(call)
        if p.startswith("/admin/repair"):
            return self._admin_repair(call, email)
        if p.startswith("/admin/orders"):
            return self._admin_orders(call, email)
        if p.startswith(("/admin/catalog", "/admin/content", "/admin/stats")) or (
            m in ("POST", "PUT", "DELETE") and re.match(r"/catalog/injectors/\d+/images", p)
        ):
            return self._admin(call, email)
        return self._problem(404, "Не найдено")

    def _telegram(self, call: Call, email: str) -> httpx.Response:
        role = USERS[email][1]
        if role == "customer" or ("/stats" in call.path and role != "admin"):
            return self._problem(403, "Недостаточно прав")
        if call.path == "/telegram/bots":
            if self.telegram_broken:
                return self._problem(500, "Ошибка")
            stats = {
                "bot": "stats",
                "username": "shop_stats_bot",
                "connected": True,
                "alerts_enabled": False,
            }
            orders = {
                "bot": "orders",
                "username": self.orders_bot,
                "connected": False,
                "alerts_enabled": False,
            }
            return httpx.Response(200, json=[stats, orders] if role == "admin" else [orders])
        if call.method == "DELETE":
            return httpx.Response(204)
        if self.orders_bot is None:
            return self._problem(409, "Бот сейчас не работает, попробуйте позже")
        link = {
            "username": self.orders_bot,
            "code": "one-time-code",
            "url": f"https://t.me/{self.orders_bot}?start=one-time-code",
            "expires_in_seconds": 600,
        }
        return httpx.Response(200, json=link)

    def _admin_vehicles(self, call: Call, email: str) -> httpx.Response:
        if USERS[email][1] != "admin":
            return self._problem(403, "Недостаточно прав")
        m, p = call.method, call.path.removeprefix("/admin/vehicles")
        if m == "PUT":
            if "/9999/" in p:
                return self._problem(404, "Запись не найдена")
            return httpx.Response(204)
        if p == "/disputed":
            return httpx.Response(200, json=KNOWLEDGE)
        if p == "/engines":
            row = {"id": 1, "name": "BMW N57 3.0d", "parts_count": 3, "models_count": 2}
            return httpx.Response(200, json=[row] if call.params.get("q") != "нет" else [])
        if p == "/missing":
            row = {"make": "ЗИЛ", "model": "130 <b>", "engine": None, "count": 4}
            return httpx.Response(200, json=[row])
        if p == "/engines/1":
            engine = {"id": 1, "name": "BMW N57 3.0d", "aliases": "N57D30|N57S", "source_url": None}
            return httpx.Response(200, json={**engine, **KNOWLEDGE})
        return self._problem(404, "Двигатель не найден")

    def _admin_services(self, call: Call) -> httpx.Response:
        m, p = call.method, call.path
        base = "/admin/repair-services"
        if (m, p) == ("GET", base):
            return httpx.Response(200, json=self.services)
        if (m, p) == ("POST", base):
            if len(call.json.get("title", "")) < 2:
                return self._problem(422, "Ошибка валидации")
            created = {
                "id": 100 + len(self.services),
                "position": len(self.services) + 1,
                **call.json,
            }
            self.services.append(created)
            return httpx.Response(201, json=created)
        found = re.fullmatch(rf"{base}/(\d+)(/move)?", p)
        if not found:
            return self._problem(404, "Не найдено")
        item: dict[str, Any] | None = next(
            (s for s in self.services if s["id"] == int(found.group(1))), None
        )
        if item is None:
            return self._problem(404, "Услуга не найдена")
        if m == "PATCH":
            item.update(call.json)
            return httpx.Response(200, json=item)
        if m == "DELETE":
            self.services.remove(item)
            return httpx.Response(204)
        if m == "POST" and found.group(2):
            index = self.services.index(item)
            other = index - 1 if call.params["direction"] == "up" else index + 1
            if 0 <= other < len(self.services):
                self.services[index], self.services[other] = (
                    self.services[other],
                    self.services[index],
                )
            return httpx.Response(204)
        return self._problem(404, "Не найдено")

    def _admin_settings(self, call: Call) -> httpx.Response:
        titles = {
            "online_payment_enabled": "Оплата картой онлайн",
            "cash_payment_enabled": "Оплата при получении",
        }

        def item(key: str) -> dict[str, Any]:
            return {
                "key": key,
                "title": titles[key],
                "description": "Описание настройки",
                "value": self.settings[key],
                "updated_at": None,
                "updated_by_email": None,
            }

        m, p = call.method, call.path
        if (m, p) == ("GET", "/admin/settings/shop"):
            return httpx.Response(
                200, json={**self.shop, "updated_at": None, "updated_by_email": None}
            )
        if (m, p) == ("PUT", "/admin/settings/shop"):
            if not call.json.get("shop_name", "").strip():
                return self._problem(
                    422,
                    "Ошибка валидации",
                    errors=[
                        {"loc": ["body", "shop_name"], "msg": "Название обязательно", "type": "x"}
                    ],
                )
            self.shop.update(call.json)
            return httpx.Response(
                200, json={**self.shop, "updated_at": None, "updated_by_email": None}
            )
        if (m, p) == ("PUT", "/admin/settings/home"):
            # Как в api: пустое поле означает «текст по умолчанию».
            self.shop.update({k: v.strip() or HOME_DEFAULTS[k] for k, v in call.json.items()})
            return httpx.Response(
                200, json={**self.shop, "updated_at": None, "updated_by_email": None}
            )
        if (m, p) == ("GET", "/admin/settings"):
            return httpx.Response(200, json=[item(k) for k in titles])
        key = p.rsplit("/", 1)[1]
        if m == "PUT" and key in titles:
            self.settings[key] = bool(call.json["value"])
            return httpx.Response(200, json=item(key))
        return self._problem(404, "Такой настройки нет")

    def _cart_out(self, cart: dict[int, int]) -> dict[str, Any]:
        lines = []
        for injector_id, quantity in cart.items():
            item = INJECTORS[injector_id]
            lines.append(
                {
                    "injector_id": injector_id,
                    "oem_number": item["oem_number"],
                    "title": item["title"],
                    "unit_price_kopecks": item["price_kopecks"],
                    "quantity": quantity,
                    "line_total_kopecks": item["price_kopecks"] * quantity,
                    "cash_unit_price_kopecks": cash_price(item),
                    "cash_line_total_kopecks": cash_price(item) * quantity,
                    "stock": item["stock"],
                    "available": quantity <= item["stock"],
                }
            )
        return {
            "items": lines,
            "total_kopecks": sum(line["line_total_kopecks"] for line in lines),
            "cash_total_kopecks": sum(line["cash_line_total_kopecks"] for line in lines),
            "can_checkout": bool(lines),
        }

    def _order(self, order_id: str, cart: dict[int, int], method: str = "online") -> dict[str, Any]:
        out = self._cart_out(cart)
        return {
            "id": order_id,
            "status": "PENDING_PAYMENT",
            "payment_method": method,
            "total_kopecks": out["cash_total_kopecks" if method == "cash" else "total_kopecks"],
            "currency": "RUB",
            "created_at": "2026-11-10T10:00:00Z",
            "expires_at": "2026-11-10T11:00:00Z",
            "paid_at": None,
            "items": [
                {
                    "injector_id": line["injector_id"],
                    "oem_number": line["oem_number"],
                    "title": line["title"],
                    "unit_price_kopecks": line[
                        "cash_unit_price_kopecks" if method == "cash" else "unit_price_kopecks"
                    ],
                    "quantity": line["quantity"],
                    "line_total_kopecks": line[
                        "cash_line_total_kopecks" if method == "cash" else "line_total_kopecks"
                    ],
                }
                for line in out["items"]
            ],
        }

    def _admin_orders(self, call: Call, email: str) -> httpx.Response:
        """Раздел «Заказы»: администратор и мастер. Продление и подтверждение оплаты только у заказа при получении."""
        m, p = call.method, call.path
        if USERS[email][1] not in ("admin", "master"):
            return self._problem(403, "Недостаточно прав")

        def admin_view(order: dict[str, Any]) -> dict[str, Any]:
            return {
                **order,
                "status": self.order_status,
                "paid_at": "2026-11-10T12:00:00Z" if self.order_status == "PAID" else None,
                "user_id": "44444444-4444-4444-8444-444444444444",
                "user_email": email,
                "confirmed_by_email": email if self.order_status == "PAID" else None,
            }

        if (m, p) == ("GET", "/admin/orders"):
            wanted = call.params.get("payment_method")
            items = [
                admin_view(o)
                for o in self.orders.values()
                if not wanted or o["payment_method"] == wanted
            ]
            return httpx.Response(200, json={"items": items, "next_cursor": None})
        found = re.fullmatch(r"/admin/orders/([0-9a-f-]+)(?:/(extend|confirm-payment))?", p)
        if found is None or found.group(1) not in self.orders:
            return self._problem(404, "Заказ не найден")
        order = self.orders[found.group(1)]
        if m == "GET":
            return httpx.Response(200, json=admin_view(order))
        if order["payment_method"] != "cash":
            return self._problem(409, "Только для заказа с оплатой при получении")
        if self.order_status != "PENDING_PAYMENT":
            return self._problem(409, "Заказ уже не ожидает оплаты")
        if found.group(2) == "confirm-payment":
            self.order_status = "PAID"
        elif call.json.get("add_days", 1) > 400:
            return self._problem(422, "Срок слишком большой")
        return httpx.Response(200, json=admin_view(order))

    def _admin_repair(self, call: Call, email: str) -> httpx.Response:
        """Раздел «Клиенты»: чтение доступно мастеру, изменения только администратору (как в api)."""
        m, p = call.method, call.path
        role = USERS[email][1]
        # Мастеру кроме чтения доступны описание работ, завершение и отмена ремонта; остальное только администратору.
        master_may = (
            m == "GET"
            or (m == "PATCH" and "/jobs/" in p)
            or p.endswith(("/complete", "/cancel", "/repair", "/part"))
        )
        if role not in ("admin", "master") or (not master_may and role != "admin"):
            return self._problem(403, "Недостаточно прав")
        base = "/admin/repair"
        if (m, p) == ("GET", f"{base}/contacts"):
            if len(call.params["q"]) < 3:
                return self._problem(422, "Слишком короткий запрос")
            return httpx.Response(200, json=self.contacts)
        if m == "POST" and p in (f"{base}/requests/repair", f"{base}/requests/part"):
            return httpx.Response(201, json={"id": REQUEST_NEW, "status": "NEW"})
        if (m, p) == ("GET", f"{base}/search"):
            if len(call.params.get("q", "")) < 3:
                return self._problem(422, "Слишком короткий запрос")
            return httpx.Response(
                200,
                json={
                    "clients": [client_item()],
                    "requests": [request_item(REQUEST_NEW, "NEW")],
                    "accounts": [
                        {
                            "id": "u1",
                            "email": "ivan@example.com",
                            "name": None,
                            "phone": None,
                            "created_at": "2026-10-01T10:00:00+00:00",
                            "is_active": True,
                        }
                    ],
                },
            )
        if (m, p) == ("GET", f"{base}/clients"):
            if call.params.get("q") and len(call.params["q"]) < 3:
                return self._problem(422, "Слишком короткий запрос")
            nxt = (
                "c2" if call.params.get("limit") == "1" and not call.params.get("cursor") else None
            )
            return httpx.Response(200, json={"items": [client_item()], "next_cursor": nxt})
        if m == "GET" and p == f"{base}/clients/{CLIENT_ID}":
            return httpx.Response(
                200,
                json={
                    **client_item(),
                    "comment": "Заметка <i>мастера</i>",
                    "account_email": "ivan@example.com",
                    "jobs": [job_item()],
                },
            )
        if m == "GET" and p.startswith(f"{base}/clients/"):
            return self._problem(404, "Клиент не найден")
        if (m, p) == ("GET", f"{base}/requests"):
            part = request_item(
                REQUEST_PART,
                "NEW",
                name="Анна Кузнецова",
                kind="part",
                vehicle=None,
                description="Нужна партия <b>одной</b> серии",
                quantity=4,
                injector_id=2,
                part_article="095000-5550",
                part_manufacturer="Denso",
                part_name="Форсунка Denso",
            )
            items = [
                request_item(REQUEST_NEW, "NEW"),
                request_item(REQUEST_TAKEN, "IN_PROGRESS"),
                part,
            ]
            if call.params.get("kind"):
                items = [i for i in items if i["kind"] == call.params["kind"]]
            if call.params.get("status"):
                items = [i for i in items if i["status"] == call.params["status"]]
            return httpx.Response(200, json={"items": items, "next_cursor": None})
        if (m, p) == ("GET", f"{base}/accounts"):
            account = {
                "id": "u1",
                "email": "ivan@example.com",
                "name": None,
                "phone": None,
                "created_at": "2026-10-01T10:00:00+00:00",
                "is_active": True,
            }
            return httpx.Response(200, json={"items": [account], "next_cursor": None})
        if (m, p) == ("POST", f"{base}/clients"):
            if call.json["name"] == "Дубль":
                return self._problem(409, f"Клиент с таким телефоном уже есть: {CLIENT_ID}")
            return httpx.Response(
                201, json={**client_item(), "comment": None, "account_email": None, "jobs": []}
            )
        if m == "PATCH" and p == f"{base}/clients/{CLIENT_ID}":
            if call.json.get("phone") == "занят":
                return self._problem(409, f"Клиент с таким телефоном уже есть: {CLIENT_ID}")
            return httpx.Response(
                200, json={**client_item(), "comment": None, "account_email": None, "jobs": []}
            )
        if m == "POST" and p == f"{base}/clients/{CLIENT_ID}/jobs":
            return httpx.Response(201, json=job_item())
        if (
            "/jobs/" in p
            and m in ("PATCH", "POST", "PUT")
            and not p.endswith(("/accept", "/reject"))
        ):
            if JOB_CLOSED in p and p.endswith(("/complete", "/cancel")):
                return self._problem(409, "Недопустимый переход статуса ремонта: DONE -> CANCELLED")
            if p.endswith("/price") and call.json["price_kopecks"] > 100_000_000:
                return self._problem(422, "Сумма слишком большая")
            return httpx.Response(200, json=job_item())
        if m == "POST" and p.endswith("/accept"):
            if REQUEST_BUSY in p:
                return self._problem(409, "Заявка уже обработана: статус IN_PROGRESS")
            return httpx.Response(200, json={"client": client_item(), "job": job_item()})
        if m == "POST" and p.endswith("/process"):
            if REQUEST_BUSY in p:
                return self._problem(409, "Заявка уже обработана: статус DONE")
            return httpx.Response(204)
        if m == "POST" and p.endswith("/reject"):
            if REQUEST_BUSY in p:
                return self._problem(409, "Заявка уже обработана: статус REJECTED")
            return httpx.Response(204)
        return self._problem(404, "Не найдено")

    def _admin_categories(self, call: Call) -> httpx.Response:
        m, p = call.method, call.path
        base = "/admin/catalog/vehicle-categories"
        if (m, p) == ("GET", base):
            rows = [
                {**c, "position": n, "injectors_count": 3 - n}
                for n, c in enumerate(self.vehicle_categories, 1)
            ]
            return httpx.Response(200, json=rows)
        if (m, p) == ("POST", base):
            if call.json["name"].lower() == "грузовые":
                return self._problem(409, "Тип техники с таким названием уже есть")
            return httpx.Response(
                201, json={"id": 50, "position": 9, "injectors_count": 0, **call.json}
            )
        if p.endswith("/9999") or "/9999/" in p:
            return self._problem(404, "Тип техники не найден")
        if m == "PATCH" and call.json["name"].lower() == "грузовые":
            return self._problem(409, "Тип техники с таким названием уже есть")
        if m in ("PATCH", "DELETE", "POST"):
            return httpx.Response(204)
        return self._problem(404, "Не найдено")

    def _garage(self, call: Call) -> httpx.Response:
        """Автомобили пользователя: как в api (лимит 5, двигатель из справочника или текстом, 404 для чужого)."""
        if self._user(call) is None:
            return self._problem(401, "Требуется авторизация")
        m, p = call.method, call.path
        if (m, p) == ("GET", "/garage"):
            return httpx.Response(200, json=self.garage)
        if m == "GET" and (found := re.fullmatch(r"/garage/(\d+)/parts", p)):
            car = next((v for v in self.garage if v["id"] == int(found.group(1))), None)
            if car is None or not car["engine"]:
                return self._problem(404, "Автомобиль не найден")
            return httpx.Response(200, json=CAR_PARTS)
        if (m, p) == ("POST", "/garage"):
            if len(self.garage) >= 5:
                return self._problem(409, "Можно сохранить не больше 5 автомобилей")
            body = call.json
            if body.get("vehicle_model_id"):
                body = {**body, "make": "BMW", "model": "3 Series E90"}
            engine = next((e for e in self.engines if e["id"] == body.get("engine_id")), None)
            vehicle = {
                "id": len(self.garage) + 1,
                "make": body["make"],
                "model": body["model"],
                "engine": engine,
                "engine_text": None if engine else body.get("engine_text"),
            }
            self.garage.append(vehicle)
            return httpx.Response(201, json=vehicle)
        if m == "DELETE" and p.startswith("/garage/"):
            vehicle_id = int(p.rsplit("/", 1)[1])
            if all(v["id"] != vehicle_id for v in self.garage):
                return self._problem(404, "Автомобиль не найден")
            self.garage = [v for v in self.garage if v["id"] != vehicle_id]
            return httpx.Response(204)
        return self._problem(404, "Не найдено")

    def _admin_analogs(self, call: Call, injector_id: int, other: str | None) -> httpx.Response:
        """Связанные товары для админки: чтение, добавление, удаление (как в api, с запретом связи с собой)."""
        m = call.method
        if m == "GET":
            return httpx.Response(200, json=self.analog_links)
        if other is None:
            return self._problem(404, "Не найдено")
        if int(other) == injector_id:
            return self._problem(422, "Товар не может быть аналогом самого себя")
        if int(other) == 9999:
            return self._problem(422, "Аналогом может быть только товар того же класса")
        return httpx.Response(204)

    def _admin_dictionaries(self, call: Call) -> httpx.Response:
        """Производители, типы форсунок, приводы: заглушка админского API справочников."""
        m, p = call.method, call.path
        key = p.split("/")[3]
        base = f"/admin/catalog/{key}"
        if "/manufacturers/" in p and key == "classes":  # привязка производителя к классу
            if m == "DELETE" and p.endswith("/manufacturers/1"):
                return self._problem(409, "У производителя есть товары этого класса (3)")
            if p.endswith("/manufacturers/9999"):
                return self._problem(404, "Производитель: значение не найдено")
            return httpx.Response(204)
        if (m, p) == ("GET", base):
            source = {
                "classes": DICT_CLASSES,
                "manufacturers": [
                    {"id": 1, "name": "Bosch", "slug": "bosch"},
                    {"id": 2, "name": "Denso", "slug": "denso"},
                ],
                "types": DICT_TYPES,
                "actuators": DICT_ACTUATORS,
            }[key]
            rows = [
                {
                    **row,
                    "position": None if key == "manufacturers" else n,
                    "injectors_count": 3 - n,
                }
                for n, row in enumerate(source, 1)
            ]
            return httpx.Response(200, json=rows)
        if (m, p) == ("POST", base):
            if call.json["name"].lower() == "дубль":
                return self._problem(409, "Значение с таким названием уже есть в списке")
            return httpx.Response(
                201,
                json={"id": 50, "slug": "new", "position": 9, "injectors_count": 0, **call.json},
            )
        if p.endswith("/9999") or "/9999/" in p:
            return self._problem(404, "Значение не найдено")
        if m == "PATCH" and call.json["name"].lower() == "дубль":
            return self._problem(409, "Значение с таким названием уже есть в списке")
        if m == "DELETE" and p.endswith("/1"):
            return self._problem(409, "Значение используется у товаров (3): сначала смените его")
        if m in ("PATCH", "DELETE", "POST"):
            return httpx.Response(204)
        return self._problem(404, "Не найдено")

    def _admin_stats(self, call: Call) -> httpx.Response:
        """Отчёт по присланному периоду: по точке на день (или неделю, месяц), просмотры только в первой."""
        start = date.fromisoformat(call.params["from"])
        end = date.fromisoformat(call.params["to"])
        group = call.params.get("group", "day")
        points = []
        cursor = start
        while cursor <= end:
            points.append(
                {
                    "start": cursor.isoformat(),
                    "page_views": 120 if cursor == start else 0,
                    "product_views": 45 if cursor == start else 0,
                    "registrations": 3 if cursor == start else 0,
                    "repair_requests": 7 if cursor == start else 0,
                    "part_requests": 6 if cursor == start else 0,
                    "orders_created": 5 if cursor == start else 0,
                    "orders": 2 if cursor == start else 0,
                    "revenue_kopecks": 1_500_000 if cursor == start else 0,
                }
            )
            cursor += timedelta(days={"day": 1, "week": 7, "month": 30}[group])
        report = {
            "date_from": start.isoformat(),
            "date_to": end.isoformat(),
            "group": group,
            "views_tracked_since": "2026-03-01",
            "totals": {
                "page_views": 120,
                "product_views": 45,
                "registrations": 3,
                "repair_requests": 7,
                "part_requests": 6,
                "orders_created": 5,
                "orders": 2,
                "revenue_kopecks": 1_500_000,
            },
            "points": points,
            "top_viewed": [
                {
                    "injector_id": 1,
                    "oem_number": "0 445 110 183",
                    "title": "Форсунка <b>Bosch</b>",
                    "views": 30,
                }
            ],
            "top_purchased": [
                {
                    "injector_id": 2,
                    "oem_number": "095000-5550",
                    "title": "Форсунка Denso",
                    "quantity": 4,
                    "revenue_kopecks": 1_200_000,
                }
            ],
        }
        return httpx.Response(200, json=report)

    def _admin_content(self, call: Call) -> httpx.Response:
        m, p = call.method, call.path
        if (m, p) == ("GET", "/admin/content"):
            faq = [{**i, "position": n, "is_active": True} for n, i in enumerate(ABOUT["faq"], 1)]
            return httpx.Response(
                200,
                json={
                    "pages": [ABOUT["shop"], ABOUT["repair"]],
                    "faq": faq,
                    "photos": ABOUT["photos"],
                    "photos_max": 12,
                },
            )
        if (m, p) == ("POST", "/admin/content/photos"):
            if self.image_limit_reached:
                return self._problem(409, "Достигнут лимит фотографий: 12")
            return httpx.Response(201, json=ABOUT["photos"][0])
        if m == "PATCH" and re.fullmatch(r"/admin/content/photos/\d+", p):
            return httpx.Response(200, json={**ABOUT["photos"][0], **call.json})
        if m in ("DELETE", "POST") and re.fullmatch(r"/admin/content/photos/\d+(/move)?", p):
            if "/9999" in p:
                return self._problem(404, "Фото не найдено")
            return httpx.Response(204)
        if m == "PUT" and re.fullmatch(r"/admin/content/pages/(about_shop|about_repair)", p):
            return httpx.Response(200, json={"slug": p.rsplit("/", 1)[1], **call.json})
        if (m, p) == ("POST", "/admin/content/faq"):
            return httpx.Response(201, json={"id": 50, "position": 3, **call.json})
        if m == "PATCH" and re.fullmatch(r"/admin/content/faq/\d+", p):
            return httpx.Response(200, json={"id": 1, "position": 1, **call.json})
        if m in ("DELETE", "POST") and re.fullmatch(r"/admin/content/faq/\d+(/move)?", p):
            if p.endswith("/9999") or "/9999/" in p:
                return self._problem(404, "Вопрос не найден")
            return httpx.Response(204)
        return self._problem(404, "Не найдено")

    def _admin(self, call: Call, email: str) -> httpx.Response:
        if USERS[email][1] != "admin":
            return self._problem(403, "Недостаточно прав")
        m, p = call.method, call.path
        if p == "/admin/stats":
            return self._admin_stats(call)
        if p.startswith("/admin/catalog/vehicle-categories"):
            return self._admin_categories(call)
        if re.match(r"/admin/catalog/(classes|manufacturers|types|actuators)", p):
            return self._admin_dictionaries(call)
        if p.startswith("/admin/content"):
            return self._admin_content(call)
        if found := re.fullmatch(r"/admin/catalog/injectors/(\d+)/analogs(?:/(\d+))?", p):
            return self._admin_analogs(call, int(found.group(1)), found.group(2))
        if (m, p) == ("GET", "/admin/catalog/injectors"):
            return httpx.Response(
                200, json={"items": list(INJECTORS.values()), "next_cursor": None}
            )
        if m == "GET" and (found := re.fullmatch(r"/admin/catalog/injectors/(\d+)", p)):
            return httpx.Response(200, json=INJECTORS[int(found.group(1))])
        if (m, p) == ("POST", "/admin/catalog/injectors"):
            if call.json["oem_number"] == "DUP-001":
                return self._problem(409, "Товар с таким артикулом и состоянием уже существует")
            return httpx.Response(201, json={**INJECTORS[1], "id": 99, **call.json})
        if m == "PATCH":
            return httpx.Response(200, json={**INJECTORS[1], **call.json})
        if m == "POST" and (found := re.fullmatch(r"/catalog/injectors/(\d+)/images", p)):
            if int(found.group(1)) == 9999:
                return self._problem(404, "Товар не найден")
            if self.image_limit_reached:
                return self._problem(409, "Достигнут лимит изображений: 5")
            return httpx.Response(201, json=INJECTORS[int(found.group(1))])
        if m == "PUT" and (found := re.fullmatch(r"/catalog/injectors/(\d+)/images/order", p)):
            if 999 in call.json["image_ids"]:
                return self._problem(422, "Укажите ровно те изображения, что есть у товара")
            return httpx.Response(200, json=INJECTORS[int(found.group(1))])
        if m == "DELETE" and re.fullmatch(r"/catalog/injectors/(\d+)/images/(\d+)", p):
            if p.startswith("/catalog/injectors/9999/"):
                return self._problem(404, "Товар не найден")
            return httpx.Response(204)
        return self._problem(404, "Не найдено")
