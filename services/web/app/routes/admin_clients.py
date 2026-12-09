"""Раздел «Клиенты» (ремонт): поиск, клиенты, заявки с сайта, аккаунты (мастер и администратор).

Просмотр доступен сотруднику (администратор и мастер), изменения (приём заявок, клиенты, ремонты) только администратору.
Роль проверяется тут, чтобы не показывать лишнее, а настоящая проверка выполняется в api на каждый запрос. Кнопки
админских действий скрываются от мастера в шаблонах.
"""

import re
from typing import Annotated, Any

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import RedirectResponse, Response

from app.api_client import ApiError
from app.deps import AdminDep, ApiDep, StaffDep
from app.errors import is_htmx
from app.templating import parse_rubles, render

router = APIRouter(prefix="/admin/repair")

_API = "/admin/repair"
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
REQUEST_STATUSES = {
    "": "Все",
    "NEW": "Новые",
    "IN_PROGRESS": "В работе",
    "REJECTED": "Отклонённые",
    "DONE": "Закрытые",
}
REQUEST_KINDS = {"": "Все", "repair": "На ремонт", "part": "На товар"}
SOURCE_LABELS = {"site_request": "заявка с сайта", "manual": "добавлен вручную"}
CANCEL_REASON_LABELS = {
    "client_declined": "Клиент отказался",
    "not_repairable": "Ремонт невозможен",
    "other": "Другое",
}
JOB_STATUS_LABELS = {
    "IN_PROGRESS": ("В работе", "amber"),
    "DONE": ("Завершён", "green"),
    "CANCELLED": ("Отменён", "gray"),
}


def _existing_client_id(detail: str) -> str | None:
    """id существующего клиента из текста ошибки 409 («Клиент с таким телефоном уже есть: <id>»)."""
    found = _UUID.search(detail)
    return found.group(0) if found else None


async def _search_page(
    api: ApiDep, path: str, q: str, cursor: str = "", **extra: Any
) -> tuple[dict[str, Any], str | None]:
    """Страница списка из api. Короткий поисковый запрос (422) показывается подсказкой, а не ошибкой страницы."""
    params: dict[str, Any] = {"limit": 20, **extra}
    if q.strip():
        params["q"] = q.strip()
    if cursor:
        params["cursor"] = cursor
    try:
        return await api.get(f"{_API}{path}", auth=True, params=params), None
    except ApiError as exc:
        if exc.status != 422:
            raise
        return {
            "items": [],
            "next_cursor": None,
        }, "Введите не менее 3 символов или проверьте параметры."


# ------------------------------------------------------------------------------------ поиск
@router.get("")
async def search_page(request: Request, api: ApiDep, _staff: StaffDep, q: str = "") -> Response:
    context: dict[str, Any] = {"q": q, "results": None, "notice": None}
    if q.strip():
        try:
            context["results"] = await api.get(f"{_API}/search", auth=True, params={"q": q.strip()})
        except ApiError as exc:
            if exc.status != 422:
                raise
            context["notice"] = "Введите не менее 3 символов: телефон, почту или имя."
    return render(request, "admin/clients/search.html", {**context, "source_labels": SOURCE_LABELS})


# ------------------------------------------------------------------------------------ клиенты
@router.get("/clients")
async def clients_list(
    request: Request, api: ApiDep, _staff: StaffDep, q: str = "", cursor: str = ""
) -> Response:
    page, notice = await _search_page(api, "/clients", q, cursor)
    context = {
        "items": page["items"],
        "next_cursor": page["next_cursor"],
        "q": q,
        "notice": notice,
        "source_labels": SOURCE_LABELS,
    }
    if is_htmx(request) and cursor:
        return render(
            request, "admin/clients/_client_rows.html", context
        )  # только следующие строки
    return render(request, "admin/clients/list.html", context)


@router.get("/clients/new")
async def client_new(request: Request, api: ApiDep, _admin: AdminDep, check: str = "") -> Response:
    """Форма нового клиента. `check` (телефон или почта) заранее показывает совпадения: был ли уже такой клиент."""
    matches: dict[str, Any] | None = None
    notice: str | None = None
    if check.strip():
        try:
            matches = await api.get(f"{_API}/search", auth=True, params={"q": check.strip()})
        except ApiError as exc:
            if exc.status != 422:
                raise
            notice = "Введите не менее 3 символов телефона или почты."
    return render(
        request,
        "admin/clients/new.html",
        {
            "values": {},
            "form_error": None,
            "existing_id": None,
            "check": check,
            "matches": matches,
            "check_notice": notice,
        },
    )


@router.post("/clients")
async def client_create(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    name: Annotated[str, Form()],
    phone: Annotated[str, Form()] = "",
    email: Annotated[str, Form()] = "",
    source_note: Annotated[str, Form()] = "",
    comment: Annotated[str, Form()] = "",
) -> Response:
    values = {
        "name": name.strip(),
        "phone": phone.strip(),
        "email": email.strip(),
        "source_note": source_note.strip(),
        "comment": comment.strip(),
    }
    error: str | None = None
    existing_id: str | None = None
    if len(values["name"]) < 2:
        error = "Укажите имя клиента."
    elif not values["phone"] and not values["email"]:
        error = "Укажите телефон или почту клиента."
    else:
        body = {k: (v or None) for k, v in values.items()}
        try:
            card = await api.post(f"{_API}/clients", auth=True, json=body)
            request.state.session.flash("Клиент добавлен.", "success")
            return RedirectResponse(f"/admin/repair/clients/{card['id']}", status_code=303)
        except ApiError as exc:
            if exc.status not in (409, 422):
                raise
            error = exc.detail
            existing_id = _existing_client_id(exc.detail) if exc.status == 409 else None
    return render(
        request,
        "admin/clients/new.html",
        {"values": values, "form_error": error, "existing_id": existing_id},
        422,
    )


@router.get("/clients/{client_id}")
async def client_card(request: Request, api: ApiDep, _staff: StaffDep, client_id: str) -> Response:
    card = await api.get(f"{_API}/clients/{client_id}", auth=True)
    return render(
        request,
        "admin/clients/card.html",
        {
            "client": card,
            "source_labels": SOURCE_LABELS,
            "job_labels": JOB_STATUS_LABELS,
            "reason_labels": CANCEL_REASON_LABELS,
        },
    )


@router.post("/clients/{client_id}")
async def client_update(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    client_id: str,
    name: Annotated[str, Form()],
    phone: Annotated[str, Form()] = "",
    email: Annotated[str, Form()] = "",
    source_note: Annotated[str, Form()] = "",
    comment: Annotated[str, Form()] = "",
) -> Response:
    session = request.state.session
    if len(name.strip()) < 2 or not (phone.strip() or email.strip()):
        session.flash("Укажите имя и хотя бы телефон или почту.", "error")
    else:
        # Пустое поле означает «убрать значение»: api очищает присланный null.
        body = {
            "name": name.strip(),
            "phone": phone.strip() or None,
            "email": email.strip() or None,
            "source_note": source_note.strip() or None,
            "comment": comment.strip() or None,
        }
        try:
            await api.patch(f"{_API}/clients/{client_id}", auth=True, json=body)
            session.flash("Данные клиента сохранены.", "success")
        except ApiError as exc:
            if exc.status not in (404, 409, 422):
                raise
            session.flash(exc.detail, "error")
    return RedirectResponse(f"/admin/repair/clients/{client_id}", status_code=303)


@router.post("/clients/{client_id}/jobs")
async def job_create(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    client_id: str,
    vehicle: Annotated[str, Form()],
    problem: Annotated[str, Form()],
    injector: Annotated[str, Form()] = "",
) -> Response:
    session = request.state.session
    if len(vehicle.strip()) < 2 or len(problem.strip()) < 3:
        session.flash("Укажите автомобиль и описание проблемы.", "error")
    else:
        try:
            await api.post(
                f"{_API}/clients/{client_id}/jobs",
                auth=True,
                json={
                    "vehicle": vehicle.strip(),
                    "problem": problem.strip(),
                    "injector": injector.strip() or None,
                },
            )
            session.flash("Ремонт добавлен.", "success")
        except ApiError as exc:
            if exc.status not in (404, 422):
                raise
            session.flash(exc.detail, "error")
    return RedirectResponse(f"/admin/repair/clients/{client_id}", status_code=303)


# ------------------------------------------------------------------------------------ ремонт: статусы, описание, сумма
def _client_page(client_id: str) -> Response:
    """Возврат на карточку клиента. client_id приходит из формы, поэтому берётся только если это настоящий UUID:
    иначе подставленное значение могло бы увести пользователя на чужой адрес."""
    if _UUID.fullmatch(client_id.lower()):
        return RedirectResponse(f"/admin/repair/clients/{client_id.lower()}", status_code=303)
    return RedirectResponse("/admin/repair/clients", status_code=303)


async def _job_call(
    request: Request, api: ApiDep, method: str, path: str, ok: str, **kwargs: Any
) -> bool:
    """Вызов API по ремонту. Ожидаемые отказы (нет такого ремонта, недопустимый переход) показываем сообщением."""
    session = request.state.session
    try:
        await api.request(method, path, auth=True, **kwargs)
        session.flash(ok, "success")
        return True
    except ApiError as exc:
        if exc.status not in (404, 409, 422):
            raise
        session.flash(exc.detail, "error")
        return False


def _kopecks(raw: str) -> tuple[int | None, bool]:
    """Сумма из формы (рубли) -> копейки. Второе значение: поле заполнено, но введено неверно."""
    if not raw.strip():
        return None, False
    value = parse_rubles(raw)
    return value, value is None


@router.post("/jobs/{job_id}")
async def job_update(
    request: Request,
    api: ApiDep,
    _staff: StaffDep,
    job_id: str,
    client_id: Annotated[str, Form()],
    works_description: Annotated[str, Form()] = "",
    problem: Annotated[str, Form()] = "",
) -> Response:
    """Описание работ и проблема (мастер и администратор)."""
    if problem.strip() and len(problem.strip()) < 3:
        request.state.session.flash("Опишите проблему подробнее.", "error")
        return _client_page(client_id)
    body: dict[str, Any] = {
        "works_description": works_description.strip().replace("\r\n", "\n") or None
    }
    if problem.strip():
        body["problem"] = problem.strip()
    await _job_call(request, api, "PATCH", f"{_API}/jobs/{job_id}", "Ремонт сохранён.", json=body)
    return _client_page(client_id)


@router.post("/jobs/{job_id}/complete")
async def job_complete(
    request: Request, api: ApiDep, _staff: StaffDep, job_id: str, client_id: Annotated[str, Form()]
) -> Response:
    await _job_call(request, api, "POST", f"{_API}/jobs/{job_id}/complete", "Ремонт завершён.")
    return _client_page(client_id)


@router.post("/jobs/{job_id}/cancel")
async def job_cancel(
    request: Request,
    api: ApiDep,
    staff: StaffDep,
    job_id: str,
    client_id: Annotated[str, Form()],
    reason: Annotated[str, Form()],
    comment: Annotated[str, Form()] = "",
    price: Annotated[str, Form()] = "",
) -> Response:
    """Отмена ремонта с причиной. Администратор может сразу указать сумму платной диагностики (в рублях)."""
    session = request.state.session
    if reason not in CANCEL_REASON_LABELS:
        session.flash("Выберите причину отмены.", "error")
        return _client_page(client_id)
    kopecks, bad_price = _kopecks(price) if staff.is_admin else (None, False)
    if bad_price:
        session.flash("Сумма диагностики: введите рубли, например 1500 или 1500,50.", "error")
        return _client_page(client_id)
    body = {"reason": reason, "comment": comment.strip() or None}
    if not await _job_call(
        request, api, "POST", f"{_API}/jobs/{job_id}/cancel", "Ремонт отменён.", json=body
    ):
        return _client_page(client_id)
    if (
        kopecks is not None
    ):  # сумма задаётся отдельным админским запросом: у мастера такого права нет
        await _job_call(
            request,
            api,
            "PUT",
            f"{_API}/jobs/{job_id}/price",
            "Сумма диагностики сохранена.",
            json={"price_kopecks": kopecks},
        )
    return _client_page(client_id)


@router.post("/jobs/{job_id}/price")
async def job_price(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    job_id: str,
    client_id: Annotated[str, Form()],
    price: Annotated[str, Form()] = "",
) -> Response:
    """Сумма ремонта в рублях (только администратор)."""
    kopecks, bad = _kopecks(price)
    if kopecks is None:
        message = (
            "Сумма: введите рубли, например 4500 или 4500,50." if bad or not price.strip() else ""
        )
        request.state.session.flash(message, "error")
        return _client_page(client_id)
    await _job_call(
        request,
        api,
        "PUT",
        f"{_API}/jobs/{job_id}/price",
        "Сумма сохранена.",
        json={"price_kopecks": kopecks},
    )
    return _client_page(client_id)


# ------------------------------------------------------------------------------------ заявки
@router.get("/requests")
async def requests_page(
    request: Request,
    api: ApiDep,
    _staff: StaffDep,
    status: str = "",
    kind: str = "",
    cursor: str = "",
) -> Response:
    extra: dict[str, str] = {}
    if status in REQUEST_STATUSES and status:
        extra["status"] = status
    if kind in REQUEST_KINDS and kind:
        extra["kind"] = kind
    page, notice = await _search_page(api, "/requests", "", cursor, **extra)
    return render(
        request,
        "admin/clients/requests.html",
        {
            "items": page["items"],
            "next_cursor": page["next_cursor"],
            "status": status,
            "statuses": REQUEST_STATUSES,
            "kind": kind,
            "kinds": REQUEST_KINDS,
            "notice": notice,
        },
    )


@router.post("/requests/{request_id}/accept")
async def request_accept(
    request: Request,
    api: ApiDep,
    _admin: AdminDep,
    request_id: str,
    name: Annotated[str, Form()] = "",
    phone: Annotated[str, Form()] = "",
    email: Annotated[str, Form()] = "",
    vehicle: Annotated[str, Form()] = "",
    injector: Annotated[str, Form()] = "",
    problem: Annotated[str, Form()] = "",
) -> Response:
    """Принимает заявку; поля формы необязательные правки (пустое поле значит «оставить как в заявке»)."""
    session = request.state.session
    edits = {
        k: v.strip()
        for k, v in {
            "name": name,
            "phone": phone,
            "email": email,
            "vehicle": vehicle,
            "injector": injector,
            "problem": problem,
        }.items()
        if v.strip()
    }
    try:
        result = await api.post(f"{_API}/requests/{request_id}/accept", auth=True, json=edits)
    except ApiError as exc:
        if exc.status not in (404, 409, 422):
            raise
        session.flash(exc.detail, "error")
        return RedirectResponse("/admin/repair/requests", status_code=303)
    session.flash("Заявка принята: клиент и ремонт созданы.", "success")
    return RedirectResponse(f"/admin/repair/clients/{result['client']['id']}", status_code=303)


@router.post("/requests/{request_id}/process")
async def request_process(
    request: Request, api: ApiDep, _admin: AdminDep, request_id: str
) -> Response:
    """Заявка на товар обработана: менеджер связался с клиентом."""
    session = request.state.session
    try:
        await api.request("POST", f"{_API}/requests/{request_id}/process", auth=True)
        session.flash("Заявка на товар отмечена обработанной.", "success")
    except ApiError as exc:
        if exc.status not in (404, 409):
            raise
        session.flash(exc.detail, "error")
    return RedirectResponse("/admin/repair/requests?kind=part", status_code=303)


@router.post("/requests/{request_id}/reject")
async def request_reject(
    request: Request, api: ApiDep, _admin: AdminDep, request_id: str
) -> Response:
    session = request.state.session
    try:
        await api.request("POST", f"{_API}/requests/{request_id}/reject", auth=True)
        session.flash("Заявка отклонена.", "success")
    except ApiError as exc:
        if exc.status not in (404, 409):
            raise
        session.flash(exc.detail, "error")
    return RedirectResponse("/admin/repair/requests", status_code=303)


# ------------------------------------------------------------------------------------ аккаунты
@router.get("/accounts")
async def accounts_page(
    request: Request,
    api: ApiDep,
    _staff: StaffDep,
    q: Annotated[str, Query()] = "",
    cursor: str = "",
) -> Response:
    page, notice = await _search_page(api, "/accounts", q, cursor)
    return render(
        request,
        "admin/clients/accounts.html",
        {"items": page["items"], "next_cursor": page["next_cursor"], "q": q, "notice": notice},
    )
