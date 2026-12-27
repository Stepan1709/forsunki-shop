"""Страница о cookie и выбор посетителя: разрешить аналитику или оставить только необходимое."""

from typing import Annotated, Literal

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse, Response

from app.deps import SettingsDep
from app.legal import PRIVACY_DATE
from app.metrika import save_choice
from app.routes.auth import safe_next
from app.templating import render

router = APIRouter(prefix="/cookies")


@router.get("")
async def cookies_page(request: Request) -> Response:
    return render(request, "cookies.html", {"policy_date": PRIVACY_DATE})


@router.post("")
async def choose(
    request: Request,
    settings: SettingsDep,
    analytics: Annotated[Literal["yes", "no"], Form()],
    next_url: Annotated[str, Form(alias="next")] = "/",
) -> Response:
    """Обычная форма: выбор работает и без JavaScript."""
    response = RedirectResponse(safe_next(next_url), status_code=303)
    save_choice(request, response, analytics, settings)
    return response
