"""Подключение своего Telegram к ботам магазина: раздел в профиле администратора и мастера.

Доступ и коды проверяет api; здесь показ и кнопки. Подключение это одноразовая ссылка на бота, поэтому страница со
ссылкой открывается ответом на POST: адреса, по которому ссылку можно подсмотреть позже, у неё нет.
"""

from typing import Any, Literal

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response

from app.api_client import ApiClient, ApiError
from app.deps import ApiDep, StaffDep
from app.templating import render

router = APIRouter(prefix="/profile/telegram")

BOTS = {
    "stats": ("Статистика и сбои", "Отчёты каждый вечер и сообщения, когда что-то сломалось."),
    "orders": ("Заказы и заявки", "Новые заказы, заявки на ремонт и на товар."),
}
_BACK = "/profile#telegram"


async def list_bots(api: ApiClient) -> list[dict[str, Any]]:
    """Боты для профиля. Раздел дополнительный: из-за ошибки в нём профиль не должен пропадать."""
    try:
        bots = await api.get("/telegram/bots", auth=True)
    except ApiError:
        return []
    return [{**b, "title": BOTS[b["bot"]][0], "about": BOTS[b["bot"]][1]} for b in bots]


@router.post("/{bot}/connect")
async def connect(
    request: Request, api: ApiDep, _staff: StaffDep, bot: Literal["stats", "orders"]
) -> Response:
    try:
        link = await api.post(f"/telegram/{bot}/link", auth=True)
    except ApiError as exc:
        if exc.status != 409:
            raise
        request.state.session.flash(exc.detail, "error")
        return RedirectResponse(_BACK, status_code=303)
    response = render(
        request,
        "telegram_connect.html",
        {"link": link, "title": BOTS[bot][0], "minutes": link["expires_in_seconds"] // 60},
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/{bot}/disconnect")
async def disconnect(
    request: Request, api: ApiDep, _staff: StaffDep, bot: Literal["stats", "orders"]
) -> Response:
    await api.delete(f"/telegram/{bot}", auth=True)
    request.state.session.flash("Бот отключён.", "success")
    return RedirectResponse(_BACK, status_code=303)
