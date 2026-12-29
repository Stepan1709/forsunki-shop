"""Корзина и оформление заказа."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse, Response

from app.api_client import ApiError, ApiUnavailable, AuthRequired
from app.deps import ApiDep, MaybeUserDep, UserDep
from app.errors import is_htmx
from app.metrika import Goal
from app.routes.verify_email import verify_url
from app.templating import render

router = APIRouter()

MAX_QUANTITY = 99


async def _payment_options(api: ApiDep) -> dict[str, bool]:
    """Какие способы оплаты сейчас доступны (раздел «Расширение → Настройки сайта»).

    Если api не ответил, считаем доступными оба: корзина не должна ломаться, а оформление всё равно проверит api и
    вернёт понятную ошибку."""
    try:
        flags: dict[str, bool] = await api.get("/settings/public")
    except (ApiError, ApiUnavailable):
        return {"online": True, "cash": True}
    return {
        "online": bool(flags.get("online_payment_enabled", True)),
        "cash": bool(flags.get("cash_payment_enabled", True)),
    }


async def _cart_context(
    api: ApiDep, cart: dict[str, object], error: str | None = None
) -> dict[str, object]:
    return {
        "cart": cart,
        "error": error,
        "idem": str(uuid.uuid4()),
        "payment": await _payment_options(api),
    }


def _changed(response: Response) -> Response:
    response.headers["HX-Trigger"] = "cart-changed"  # обновляет значок количества в шапке
    return response


@router.get("/cart")
async def cart_page(request: Request, api: ApiDep, _user: UserDep) -> Response:
    cart = await api.get("/cart", auth=True)
    return render(request, "cart.html", await _cart_context(api, cart))


@router.get("/cart/badge")
async def cart_badge(request: Request, api: ApiDep, user: MaybeUserDep) -> Response:
    count = 0
    if user:
        try:
            cart = await api.get("/cart", auth=True)
            count = sum(line["quantity"] for line in cart["items"])
        except ApiError:
            count = 0  # значок не должен ломать страницу
        except AuthRequired:
            # Сессия недействительна (токен отозван или истёк, пользователя удалили). api_client уже стёр токены,
            # поэтому остальная страница, нарисованная для вошедшего, устарела. Это публичная страница: уводить
            # гостя на вход нельзя (общий обработчик AuthRequired сделал бы именно это). Просим htmx один раз
            # перезагрузить страницу: она нарисуется уже для гостя, а значок корзины больше не запрашивается.
            response = render(request, "partials/_cart_badge.html", {"count": 0})
            response.headers["HX-Refresh"] = "true"
            return response
    return render(request, "partials/_cart_badge.html", {"count": count})


@router.post("/cart/add")
async def cart_add(
    request: Request,
    api: ApiDep,
    _user: UserDep,
    injector_id: Annotated[int, Form()],
    quantity: Annotated[int, Form()] = 1,
) -> Response:
    """Добавляет к уже лежащему в корзине количеству (api хранит абсолютное значение)."""
    current = await api.get("/cart", auth=True)
    existing = next(
        (line["quantity"] for line in current["items"] if line["injector_id"] == injector_id), 0
    )
    wanted = min(MAX_QUANTITY, max(1, existing + max(1, quantity)))
    try:
        await api.put(f"/cart/items/{injector_id}", auth=True, json={"quantity": wanted})
    except ApiError as exc:
        if exc.status not in (409, 422, 404):
            raise
        message = exc.detail if exc.status != 422 else "Недопустимое количество"
        if is_htmx(request):
            return render(request, "partials/_alert.html", {"text": message, "kind": "error"})
        request.state.session.flash(message, "error")
        return RedirectResponse(f"/shop/{injector_id}", status_code=303)
    if is_htmx(request):
        return _changed(render(request, "partials/_added.html", {"quantity": wanted}))
    request.state.session.reach_goal(Goal.CART_ADD)
    return RedirectResponse("/cart", status_code=303)


@router.post("/cart/items/{injector_id}")
async def cart_set(
    request: Request,
    api: ApiDep,
    _user: UserDep,
    injector_id: int,
    quantity: Annotated[int, Form()],
) -> Response:
    error: str | None = None
    try:
        await api.put(
            f"/cart/items/{injector_id}",
            auth=True,
            json={"quantity": max(1, min(MAX_QUANTITY, quantity))},
        )
    except ApiError as exc:
        if exc.status not in (409, 422):
            raise
        error = exc.detail
    cart = await api.get("/cart", auth=True)
    name = "partials/_cart.html" if is_htmx(request) else "cart.html"
    response = render(request, name, await _cart_context(api, cart, error))
    return _changed(response) if is_htmx(request) else response


@router.post("/cart/items/{injector_id}/remove")
async def cart_remove(request: Request, api: ApiDep, _user: UserDep, injector_id: int) -> Response:
    await api.delete(f"/cart/items/{injector_id}", auth=True)
    cart = await api.get("/cart", auth=True)
    if is_htmx(request):
        return _changed(render(request, "partials/_cart.html", await _cart_context(api, cart)))
    return RedirectResponse("/cart", status_code=303)


@router.post("/checkout")
async def checkout(
    request: Request,
    api: ApiDep,
    _user: UserDep,
    idem: Annotated[str, Form()] = "",
    payment_method: Annotated[str, Form()] = "online",
) -> Response:
    """Оформление заказа. Ключ идемпотентности создан при показе корзины: двойной клик даёт один заказ."""
    try:
        key = str(uuid.UUID(idem))
    except ValueError:
        key = str(uuid.uuid4())
    try:
        # Онлайн-заказ уходит без тела, как раньше; «при получении» передаёт способ оплаты явно.
        body = {"json": {"payment_method": "cash"}} if payment_method == "cash" else {}
        order = await api.post("/orders", auth=True, headers={"Idempotency-Key": key}, **body)
    except ApiError as exc:
        if exc.status == 403:  # почта не подтверждена (сессия могла об этом не знать)
            return RedirectResponse(verify_url("/cart"), status_code=303)
        if exc.status not in (409, 422):
            raise
        cart = await api.get("/cart", auth=True)
        return render(request, "cart.html", await _cart_context(api, cart, exc.detail), 409)
    request.state.session.reach_goal(Goal.ORDER_CREATED)
    return RedirectResponse(f"/orders/{order['id']}", status_code=303)
