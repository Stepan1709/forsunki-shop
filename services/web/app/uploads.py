"""Приём картинок из админских форм (товары, фото мастерской) и отправка в api по одной."""

from collections.abc import Sequence
from dataclasses import dataclass, field

from fastapi import Request, UploadFile
from fastapi.responses import JSONResponse, Response

from app.api_client import ApiClient, ApiError
from app.templating import MAX_IMAGE_BYTES


@dataclass
class UploadResult:
    chosen: int = 0
    uploaded: int = 0
    problems: list[str] = field(default_factory=list)


async def forward_images(
    api: ApiClient, path: str, files: Sequence[UploadFile | str] | None
) -> UploadResult:
    """Загружает файлы по одному (api принимает по одному) и собирает итог."""
    result = UploadResult()
    for file in files or []:  # без выбранных файлов поле не приходит или приходит пустой строкой
        if isinstance(file, str):
            continue
        # На 1 байт больше лимита: так видно превышение, не читая в память файл любого размера.
        data = await file.read(MAX_IMAGE_BYTES + 1)
        if not data and not file.filename:
            continue  # браузер присылает пустую часть, когда файлы не выбраны
        result.chosen += 1
        name = file.filename or "файл"
        if not data:
            result.problems.append(f"{name}: пустой файл")
        elif len(data) > MAX_IMAGE_BYTES:
            result.problems.append(f"{name}: больше 2 МБ")
        else:
            try:
                await api.post(
                    path, auth=True, files={"file": (name, data, file.content_type or "")}
                )
                result.uploaded += 1
            except ApiError as exc:
                if exc.status not in (404, 409, 413, 415):
                    raise
                if exc.status in (404, 409):
                    result.problems.append(exc.detail)
                    break  # товара нет или лимит достигнут: остальные файлы не отправляем
                result.problems.append(f"{name}: {exc.detail}")
    return result


def upload_response(request: Request, result: UploadResult, page: Response) -> Response:
    """Ответ на загрузку. Скрипт перетаскивания (static/js/image_drop.js) просит JSON (`Accept: application/json`):
    без перенаправления и сообщений в сессии, итог он показывает сам. Обычная форма получает сообщение и `page`."""
    if "application/json" in request.headers.get("accept", ""):
        return JSONResponse(
            {"chosen": result.chosen, "uploaded": result.uploaded, "problems": result.problems}
        )
    session = request.state.session
    if not result.chosen:
        session.flash("Выберите файлы с изображениями.", "error")
    if result.uploaded:
        session.flash(f"Загружено изображений: {result.uploaded}.", "success")
    if result.problems:
        session.flash("Не загружено: " + "; ".join(result.problems), "error")
    return page
