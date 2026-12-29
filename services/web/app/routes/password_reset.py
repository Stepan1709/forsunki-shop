"""«Забыли пароль?»: запросить письмо и задать новый пароль по ссылке из него."""

from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse, Response

from app.api_client import ApiError
from app.deps import ApiDep, MaybeUserDep, SessionDep
from app.templating import render

router = APIRouter()

_FORGOT = "auth/forgot_password.html"
_RESET = "auth/reset_password.html"
_TOKEN = "reset_token"  # noqa: S105  (имя поля сессии)


@router.get("/forgot-password")
async def forgot_page(request: Request, user: MaybeUserDep) -> Response:
    return render(request, _FORGOT, {"email": user.email if user else ""})


@router.post("/forgot-password")
async def forgot_submit(
    request: Request, api: ApiDep, email: Annotated[str, Form()] = ""
) -> Response:
    email = email.strip()
    try:
        await api.post("/auth/password/forgot", json={"email": email})
    except ApiError as exc:
        if exc.status not in (422, 429):
            raise
        wait = f" через {exc.retry_after} с" if exc.retry_after else " позже"
        error = "Проверьте адрес почты" if exc.status == 422 else f"Попробуйте ещё раз{wait}."
        return render(request, _FORGOT, {"email": email, "error": error}, exc.status)
    # Одинаково для любого адреса: есть ли такой аккаунт, посторонним знать незачем.
    return render(request, _FORGOT, {"email": email, "sent": True})


@router.get("/reset-password")
async def reset_page(request: Request, session: SessionDep, token: str = "") -> Response:
    if token:
        # Ключ сразу уходит из адреса в серверную сессию: в истории браузера, Метрике и заголовке Referer его не будет.
        session.rotate()
        session.set(_TOKEN, token[:100])
        return RedirectResponse("/reset-password", status_code=303)
    if not session.get(_TOKEN):
        return RedirectResponse("/forgot-password", status_code=303)
    return render(request, _RESET)


@router.post("/reset-password")
async def reset_submit(
    request: Request,
    session: SessionDep,
    api: ApiDep,
    password: Annotated[str, Form()] = "",
    password2: Annotated[str, Form()] = "",
) -> Response:
    token = session.get(_TOKEN)
    if not token:
        return RedirectResponse("/forgot-password", status_code=303)
    if password != password2:
        return render(request, _RESET, {"error": "Пароли не совпадают"}, 400)
    try:
        await api.post("/auth/password/reset", json={"token": token, "password": password})
    except ApiError as exc:
        if exc.status == 422:
            return render(request, _RESET, {"error": "Пароль: от 8 до 128 символов"}, 422)
        if exc.status != 409:
            raise
        session.pop(_TOKEN)
        return render(request, _FORGOT, {"email": "", "error": exc.detail}, 409)
    # Вход закрыт на всех устройствах, в том числе здесь: прежние данные сессии больше не нужны.
    for key in (_TOKEN, "user", "access", "refresh", "access_exp"):
        session.pop(key)
    session.rotate()
    session.flash("Пароль изменён. Войдите с новым паролем.", "success")
    return RedirectResponse("/login", status_code=303)
