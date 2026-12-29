"""Действия админки: форма отправляет запрос в api, а результат показывается сообщением на следующей странице."""

from typing import Any

from fastapi import Request

from app.api_client import ApiClient, ApiError

# Ожидаемые отказы: записи уже нет, она изменилась или используется, данные неверны. Остальное это сбой, и его показывает
# общая страница ошибки.
_EXPECTED = (404, 409, 422)


async def act(
    request: Request, api: ApiClient, method: str, path: str, ok: str | None = None, **kwargs: Any
) -> bool:
    """Выполняет действие. True, если получилось; отказ api показывается его же текстом.

    `ok` не нужен, когда результат и так виден (порядок в списке)."""
    session = request.state.session
    try:
        await api.request(method, path, auth=True, **kwargs)
    except ApiError as exc:
        if exc.status not in _EXPECTED:
            raise
        session.flash(exc.detail, "error")
        return False
    if ok:
        session.flash(ok, "success")
    return True


async def move(request: Request, api: ApiClient, path: str, direction: str) -> None:
    """Сдвигает запись вверх или вниз по списку."""
    if direction not in ("up", "down"):
        request.state.session.flash("Неизвестное направление.", "error")
        return
    await act(request, api, "POST", path, params={"direction": direction})
