"""Магазин: список с фильтрами и поиском, карточка товара."""

import re
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import RedirectResponse, Response

from app.api_client import ApiError, ApiUnavailable
from app.deps import ApiDep
from app.errors import is_htmx
from app.markup import HOME, SHOP, Crumb, product
from app.product_url import product_id, product_url
from app.routes.garage import list_vehicles, selected_vehicle
from app.shop_profile import shop_of
from app.stats import record_product_view
from app.templating import CONDITION_LABELS, money, render

router = APIRouter(prefix="/shop")

PAGE_SIZE = 12
MIN_QUERY = 3  # так же, как в api: триграммный поиск работает с 3 символов


async def _vehicle_categories(api: ApiDep) -> list[dict[str, Any]]:
    """Типы техники для фильтра. Без них фильтр просто не показывается: магазин от этого не ломается."""
    try:
        items: list[dict[str, Any]] = await api.get("/catalog/vehicle-categories")
    except (ApiError, ApiUnavailable):
        return []
    return items


async def _classes(api: ApiDep) -> list[dict[str, Any]]:
    """Классы товаров (форсунки, ТНВД...). Если api не ответил, магазин работает без вкладок классов."""
    try:
        items: list[dict[str, Any]] = await api.get("/catalog/classes")
    except (ApiError, ApiUnavailable):
        return []
    return items


async def _new_items(api: ApiDep, product_class: str) -> list[dict[str, Any]]:
    try:
        params = {"class": product_class} if product_class else {}
        items: list[dict[str, Any]] = await api.get("/catalog/new", params=params)
    except (ApiError, ApiUnavailable):
        return []
    return items


async def _known_numbers(api: ApiDep, q: str) -> list[dict[str, Any]]:
    """Детали базы знаний с таким номером: товара нет, но мы знаем, что это. Сбой не мешает показать пустой результат."""
    try:
        found: list[dict[str, Any]] = await api.get("/vehicles/numbers", params={"q": q[:64]})
    except (ApiError, ApiUnavailable):
        return []
    return found[:3]


@router.get("")
async def shop_list(
    request: Request,
    api: ApiDep,
    class_: Annotated[str, Query(alias="class", max_length=100)] = "",
    manufacturer: str = "",
    type: str = "",
    condition: str = "",
    actuator: str = "",
    # Тип техники можно выбрать несколько раз (?vehicle=1&vehicle=3): подходит любой из выбранных.
    vehicle: Annotated[list[str], Query()] = [],  # noqa: B006  (FastAPI копирует значение по умолчанию)
    q: str = "",
    fit: str = "",
    cursor: str = "",
) -> Response:
    q = q.strip()
    notice: str | None = None
    # Класс товаров: из адреса, а если его нет или он неизвестен, первый по порядку. Типы, приводы и производители
    # показываются только выбранного класса, поэтому фильтры и результаты всегда относятся к одному классу.
    classes = await _classes(api)
    slugs = [c["slug"] for c in classes]
    product_class = class_ if class_ in slugs else (slugs[0] if slugs else "")
    params: dict[str, Any] = {"limit": PAGE_SIZE}
    if product_class:
        params["class"] = product_class
    filters = {
        "manufacturer": manufacturer,
        "type": type,
        "condition": condition,
        "actuator": actuator,
    }
    params.update({k: v for k, v in filters.items() if v})
    # Из адреса берём только числа: любой мусор отбрасывается, а api получает уже чистые id.
    vehicle = [v for v in dict.fromkeys(vehicle) if v.isdigit()]
    if vehicle:
        params["vehicle"] = vehicle
    if q:
        if len(q) >= MIN_QUERY:
            params["q"] = q
        else:
            notice = f"Для поиска введите не менее {MIN_QUERY} символов."
    if cursor:
        params["cursor"] = cursor
    # «Подходит к моему авто»: берём двигатель выбранного автомобиля (только из справочника) и фильтруем по нему.
    car = await selected_vehicle(api, request.state.session)
    car_engine = car["engine"]["id"] if car and car.get("engine") else None
    fit_on = bool(fit) and car_engine is not None
    if fit_on:
        params["engine_id"] = car_engine

    try:
        page = await api.get("/catalog/injectors", params=params)
    except ApiError as exc:
        if exc.status != 422:
            raise
        # Повреждённый курсор или значение фильтра из ручной правки адреса: показываем пустой результат.
        page = {"items": [], "next_cursor": None}
        notice = "Проверьте параметры поиска."

    # Строка запроса для «Показать ещё»: те же фильтры плюс курсор следующей страницы.
    keep: dict[str, Any] = {
        k: v
        for k, v in {
            "class": product_class,
            **filters,
            "q": q if len(q) >= MIN_QUERY else "",
        }.items()
        if v
    }
    if vehicle:
        keep["vehicle"] = vehicle
    if fit_on:
        keep["fit"] = "1"
    next_query = (
        urlencode({**keep, "cursor": page["next_cursor"]}, doseq=True)
        if page["next_cursor"]
        else None
    )
    context: dict[str, Any] = {
        "items": page["items"],
        "next_query": next_query,
        "notice": notice,
        # Ничего не нашлось: ссылка «Оставьте заявку» передаёт то, что искали, и форма заявки заполняется сама.
        "search_query": urlencode({**keep, "q": q} if q else keep, doseq=True),
        "known_numbers": await _known_numbers(api, q) if q and not page["items"] else [],
    }
    # Блок «Новинки» только на «чистой» странице: без поиска, фильтров и курсора. Иначе он мешал бы результатам и
    # дублировал бы карточки; сбой этого блока не должен ломать магазин, поэтому ошибки api глотаются.
    clean = not (q or cursor or vehicle or fit_on or any(filters.values()))

    if is_htmx(request):
        # «Показать ещё» присылает только следующие карточки. Смена фильтра заменяет блок результатов и, через
        # hx-swap-oob, блок новинок: он исчезает, как только начат поиск или фильтр, и возвращается, когда они очищены.
        if cursor:
            return render(request, "shop/_page.html", context)
        context["new_items"] = await _new_items(api, product_class) if clean else []
        context["new_block_oob"] = True
        return render(request, "shop/_results.html", context)

    scope = {"class": product_class} if product_class else {}
    context.update(
        classes=classes,
        shop_classes=slugs,  # для основного адреса страницы (seo.py)
        current_class=product_class,
        manufacturers=await api.get("/catalog/manufacturers", params=scope),
        types=await api.get("/catalog/types", params=scope),
        actuators=await api.get("/catalog/actuators", params=scope),
        vehicle_categories=await _vehicle_categories(api),
        values={**filters, "q": q, "vehicle": vehicle, "fit": fit_on},
        car=car,
        garage=await list_vehicles(api) if request.state.session.is_authenticated else [],
        current_url=request.url.path + ("?" + request.url.query if request.url.query else ""),
    )
    context["new_items"] = await _new_items(api, product_class) if clean else []
    context.update(_list_texts(classes, product_class, context["manufacturers"]))
    return render(request, "shop/list.html", context)


def _list_texts(
    classes: list[dict[str, Any]], product_class: str, manufacturers: list[dict[str, Any]]
) -> dict[str, Any]:
    """Заголовки страницы класса товаров: у форсунок и ТНВД они разные, иначе поисковик видит повторы."""
    name = next((c["name"] for c in classes if c["slug"] == product_class), "")
    what = f"{name} для дизельных двигателей" if name else "Магазин"
    brands = ", ".join(m["name"] for m in manufacturers[:4])
    crumbs = [HOME, SHOP]
    if product_class and product_class != classes[0]["slug"]:
        crumbs.append(Crumb(name, f"/shop?{urlencode({'class': product_class})}"))
    return {
        "heading": what,
        "page_title": f"{what}, купить новые и восстановленные",
        "page_description": f"{what}{f': {brands}' if brands else ''}. Новые и восстановленные,"
        " цены и наличие, подбор по артикулу и двигателю.",
        "crumbs": crumbs,
    }


def _card_texts(card: dict[str, Any], classes: list[dict[str, Any]]) -> dict[str, Any]:
    """Заголовок и описание товара. Артикул нужен в заголовке всегда: чаще всего ищут именно по нему."""
    title, number = card["title"], card["oem_number"]
    if _digits(number) not in _digits(title):
        title = f"{title} {number}"
    stock = "в наличии" if card["stock"] > 0 else "под заказ"
    facts = [
        f"{card['manufacturer']['name']} {number}, {CONDITION_LABELS[card['condition']].lower()}",
        f"Цена {money(card['price_kopecks'])}, {stock}",
    ]
    if card["engines"]:
        facts.append("Подходит: " + ", ".join(e["name"] for e in card["engines"][:3]))
    crumbs = [HOME, SHOP]
    product_class = card["product_class"]
    if classes and product_class["slug"] != classes[0]["slug"]:
        address = f"/shop?{urlencode({'class': product_class['slug']})}"
        crumbs.append(Crumb(product_class["name"], address))
    crumbs.append(Crumb(card["title"], product_url(card)))
    return {
        "page_title": f"{title}, купить",
        "page_description": ". ".join(facts) + ".",
        "crumbs": crumbs,
    }


def _digits(text: str) -> str:
    return re.sub(r"[\W_]", "", text).lower()


def _card_preview(request: Request, card: dict[str, Any]) -> dict[str, Any]:
    """Превью ссылки на товар: название, цена и артикул, а картинка это фото товара (если оно есть)."""
    parts = [
        f"{card['manufacturer']['name']} {card['oem_number']}",
        f"Цена: {money(card['price_kopecks'])}",
    ]
    description = " ".join(str(card.get("description") or "").split())
    if description:
        parts.append(description[:160])
    preview: dict[str, Any] = {
        "og_type": "product",
        "og_title": f"{card['title']}: {shop_of(request).shop_name}",
        "og_description": ". ".join(parts),
    }
    if card.get("image_url"):
        preview["og_image"] = card[
            "image_url"
        ]  # адрес уже абсолютный (публичное хранилище или сайт)
    return preview


@router.get("/{address}")
async def shop_card(request: Request, api: ApiDep, address: str) -> Response:
    injector_id = product_id(address)
    if injector_id is None:
        raise HTTPException(404)
    card = await api.get(f"/catalog/injectors/{injector_id}")
    path = product_url(card)
    if request.url.path != path:
        # Прежний адрес (/shop/12), переименованный товар или опечатка: один товар, один адрес.
        query = f"?{request.url.query}" if request.url.query else ""
        return RedirectResponse(path + query, status_code=301)
    await record_product_view(
        request, injector_id
    )  # только после успешного ответа api: 404 не считается
    car = await selected_vehicle(api, request.state.session)
    # Совместимость с выбранным автомобилем: известна, только если у автомобиля двигатель из справочника.
    fits = bool(
        car
        and car.get("engine")
        and any(e["id"] == car["engine"]["id"] for e in card.get("engines", []))
    )
    return render(
        request,
        "shop/card.html",
        {
            "item": card,
            "car": car,
            "fits": fits,
            "schema": [product(card, request.app.state.settings)],
            **_card_texts(card, await _classes(api)),
            **_card_preview(request, card),
        },
    )
