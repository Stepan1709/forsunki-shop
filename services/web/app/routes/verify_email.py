"""Подтверждение почты кодом из письма: ввести код, получить новый, исправить адрес."""

from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse, Response

from app.api_client import ApiError
from app.deps import ApiDep, UserDep, current_user
from app.routes.auth import safe_next
from app.templating import render

router = APIRouter(prefix="/verify-email")

_PAGE = "auth/verify_email.html"


def verify_url(next: str) -> str:
    return "/verify-email?" + urlencode({"next": safe_next(next)})


def _back(next: str) -> Response:
    return RedirectResponse(next, status_code=303)


@router.get("")
async def verify_page(request: Request, api: ApiDep, _user: UserDep, next: str = "/") -> Response:
    # Почту могли подтвердить с другого устройства: в сессии об этом ещё не знают.
    await api.refresh_user()
    user = current_user(request.state.session)
    if user is None or user.email_verified:
        return _back(safe_next(next))
    return render(request, _PAGE, {"next": safe_next(next)})


@router.post("")
async def verify_submit(
    request: Request,
    api: ApiDep,
    _user: UserDep,
    code: Annotated[str, Form()] = "",
    next: Annotated[str, Form()] = "/",
) -> Response:
    # Код часто копируют вместе с пробелами.
    digits = "".join(code.split())
    if not (digits.isascii() and digits.isdigit() and len(digits) == 4):
        return _error(request, next, "Введите 4 цифры из письма", 422)
    try:
        await api.post("/auth/email/verify", auth=True, json={"code": digits})
    except ApiError as exc:
        if exc.status not in (409, 422):
            raise
        return _error(request, next, exc.detail, exc.status)
    await api.refresh_user()
    request.state.session.flash("Почта подтверждена, спасибо!", "success")
    return _back(safe_next(next))


@router.post("/resend")
async def verify_resend(
    request: Request, api: ApiDep, _user: UserDep, next: Annotated[str, Form()] = "/"
) -> Response:
    return await _send(request, api, next, "POST")


@router.post("/change")
async def verify_change(
    request: Request,
    api: ApiDep,
    _user: UserDep,
    email: Annotated[str, Form()] = "",
    next: Annotated[str, Form()] = "/",
) -> Response:
    return await _send(request, api, next, "PUT", email.strip())


async def _send(
    request: Request, api: ApiDep, next: str, method: str, email: str | None = None
) -> Response:
    """Новый код на прежний или на исправленный адрес."""
    try:
        if method == "PUT":
            await api.put("/auth/email", auth=True, json={"email": email})
        else:
            await api.post("/auth/email/resend", auth=True)
    except ApiError as exc:
        if exc.status == 429:
            wait = f" через {exc.retry_after} с" if exc.retry_after else " позже"
            return _error(request, next, f"Новый код можно запросить{wait}.", 429)
        if exc.status == 422:
            return _error(request, next, "Проверьте адрес почты", 422)
        if exc.status != 409:
            raise
        return _error(request, next, exc.detail, 409)
    await api.refresh_user()
    request.state.session.flash("Отправили новый код. Прежний больше не действует.", "success")
    return _back(verify_url(next))


def _error(request: Request, next: str, text: str, status: int) -> Response:
    return render(request, _PAGE, {"next": safe_next(next), "error": text}, status)
