"""Бизнес-логика клиентов на ремонт: поиск, карточки, приём заявок, ручное добавление.

Через structlog пишутся только идентификаторы (client_id, job_id, request_id): телефон, почта и имя клиента в логи не
попадают.
"""

import uuid
from typing import Any

import structlog
from sqlalchemy import func, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.events import EventSink
from app.core.pagination import parse_cursor, split_page
from app.core.phone import normalize_phone
from app.modules.repair.models import RepairRequest, RepairStatus, RequestKind
from app.modules.repair_clients.models import (
    RepairClient,
    RepairClientSource,
    RepairJob,
    RepairJobStatus,
)
from app.modules.repair_clients.repository import (
    MIN_QUERY_LENGTH,
    Query,
    RepairClientsRepository,
    parse_query,
)
from app.modules.repair_clients.schemas import (
    AcceptIn,
    AcceptOut,
    AccountItem,
    AccountPage,
    ClientCard,
    ClientCreate,
    ClientItem,
    ClientPage,
    ClientUpdate,
    ContactOut,
    JobCancel,
    JobCreate,
    JobOut,
    JobPrice,
    JobUpdate,
    LastJob,
    RequestItem,
    RequestPage,
    SearchOut,
)
from app.modules.repair_clients.state import InvalidRepairTransitionError, sources_for
from app.modules.users.models import User

log = structlog.get_logger("repair_clients")

DEFAULT_LIMIT = 20
MAX_LIMIT = 100
CONTACTS_LIMIT = 5  # людей каждого вида в подсказке для заявки
VEHICLES_LIMIT = 10
SEARCH_LIMIT = 20  # сколько результатов каждого вида в едином поиске


def _job_out(job: RepairJob) -> JobOut:
    return JobOut.model_validate(job, from_attributes=True)


def _request_item(
    request: RepairRequest, job_id: uuid.UUID | None, client_id: uuid.UUID | None
) -> RequestItem:
    return RequestItem(
        id=request.id,
        status=request.status.value,
        name=request.name,
        phone=request.phone,
        email=request.email,
        kind=request.kind.value,
        vehicle=request.vehicle,
        injector=request.injector,
        description=request.description,
        quantity=request.quantity,
        injector_id=request.injector_id,
        part_article=request.part_article,
        part_manufacturer=request.part_manufacturer,
        part_name=request.part_name,
        created_at=request.created_at,
        by_staff=request.created_by is not None,
        job_id=job_id,
        client_id=client_id,
    )


def _account_item(user: User) -> AccountItem:
    return AccountItem(
        id=user.id,
        email=user.email,
        name=user.name,
        phone=user.phone,
        created_at=user.created_at,
        is_active=user.is_active,
    )


class RepairClientsService:
    def __init__(self, session: AsyncSession, events: EventSink) -> None:
        self._events = events
        self._session = session
        self._repo = RepairClientsRepository(session)

    # ----------------------------------------------------------------------------------- чтение
    async def _client_items(self, clients: list[RepairClient]) -> list[ClientItem]:
        counts, latest = await self._repo.jobs_summary([c.id for c in clients])
        items = []
        for c in clients:
            job = latest.get(c.id)
            items.append(
                ClientItem(
                    id=c.id,
                    name=c.name,
                    phone=c.phone,
                    email=c.email,
                    source=c.source,
                    source_note=c.source_note,
                    has_account=c.user_id is not None,
                    jobs_count=counts.get(c.id, 0),
                    last_job=(
                        LastJob(
                            id=job.id,
                            vehicle=job.vehicle,
                            status=job.status,
                            created_at=job.created_at,
                        )
                        if job
                        else None
                    ),
                    created_at=c.created_at,
                )
            )
        return items

    async def list_clients(self, q: str | None, cursor: str | None, limit: int) -> ClientPage:
        query = self._query_or_none(q)
        rows = await self._repo.list_clients(query, parse_cursor(cursor), limit + 1)
        page, next_cursor = split_page(rows, limit, lambda row: row)
        return ClientPage(items=await self._client_items(page), next_cursor=next_cursor)

    @staticmethod
    def _query_or_none(q: str | None) -> Query | None:
        if q is None or not q.strip():
            return None
        query = parse_query(q)
        if query is None:
            raise AppError(
                f"Для поиска введите не менее {MIN_QUERY_LENGTH} символов", status_code=422
            )
        return query

    async def get_client(self, client_id: uuid.UUID) -> ClientCard:
        client = await self._repo.get_client(client_id)
        if client is None:
            raise NotFoundError("Клиент не найден")
        item = (await self._client_items([client]))[0]
        jobs = await self._repo.jobs_of_client(client_id)
        account_email: str | None = None
        if client.user_id is not None:
            user = await self._session.get(User, client.user_id)
            account_email = user.email if user else None
        return ClientCard(
            **item.model_dump(),
            comment=client.comment,
            account_email=account_email,
            jobs=[_job_out(j) for j in jobs],
        )

    async def list_requests(
        self,
        status: RepairStatus | None,
        kind: RequestKind | None,
        cursor: str | None,
        limit: int,
    ) -> RequestPage:
        rows = await self._repo.list_requests(status, kind, parse_cursor(cursor), limit + 1)
        page, next_cursor = split_page(rows, limit, lambda row: row[0])
        return RequestPage(items=[_request_item(*r) for r in page], next_cursor=next_cursor)

    async def list_accounts(self, q: str | None, cursor: str | None, limit: int) -> AccountPage:
        query = self._query_or_none(q)
        rows = await self._repo.list_accounts(query, parse_cursor(cursor), limit + 1)
        page, next_cursor = split_page(rows, limit, lambda row: row)
        return AccountPage(items=[_account_item(u) for u in page], next_cursor=next_cursor)

    async def search(self, q: str) -> SearchOut:
        """Единый поиск: был ли такой клиент, есть ли у него заявка без ремонта и аккаунт на сайте."""
        query = parse_query(q)
        if query is None:
            raise AppError(
                f"Для поиска введите не менее {MIN_QUERY_LENGTH} символов", status_code=422
            )
        clients = await self._repo.list_clients(query, None, SEARCH_LIMIT)
        requests = await self._repo.unaccepted_requests(query, SEARCH_LIMIT)
        accounts = await self._repo.list_accounts(query, None, SEARCH_LIMIT)
        return SearchOut(
            clients=await self._client_items(clients),
            requests=[_request_item(*r) for r in requests],
            accounts=[_account_item(u) for u in accounts],
        )

    async def contacts(self, q: str) -> list[ContactOut]:
        """Кого подставить в заявку: клиенты и аккаунты, подходящие под запрос.

        Клиент и аккаунт сливаются, только если связаны или у них одна почта. Совпавшего телефона мало: в профиле его
        не подтверждают, и письмо по чужому номеру ушло бы не тому человеку."""
        query = self._query_or_none(q)
        if query is None:
            return []
        clients = await self._repo.list_clients(query, None, CONTACTS_LIMIT)
        linked = await self._repo.accounts_of(clients)
        by_id = {u.id: u for u in linked}
        by_email = {u.email: u for u in linked}
        found = await self._repo.list_accounts(query, None, CONTACTS_LIMIT)
        others = [u for u in found if u.id not in by_id]
        garage = await self._repo.garage_of([u.id for u in (*linked, *others)])
        repaired = await self._repo.job_vehicles([c.id for c in clients])

        people = []
        for c in clients:
            user = by_id.get(c.user_id) if c.user_id else by_email.get(c.email or "")
            cars = (garage.get(user.id, []) if user else []) + repaired.get(c.id, [])
            people.append(
                ContactOut(
                    id=c.id,
                    name=c.name,
                    phone=c.phone or (user.phone if user else None),
                    email=c.email or (user.email if user else None),
                    has_account=user is not None,
                    vehicles=list(dict.fromkeys(cars))[:VEHICLES_LIMIT],
                )
            )
        for u in others:
            people.append(
                ContactOut(
                    id=u.id,
                    name=u.name,
                    phone=u.phone,
                    email=u.email,
                    has_account=True,
                    vehicles=garage.get(u.id, [])[:VEHICLES_LIMIT],
                )
            )
        return people

    # ----------------------------------------------------------------------------------- клиенты: запись
    async def _link_account(self, client: RepairClient) -> None:
        """Если почта клиента совпала с аккаунтом сайта, запоминаем связь (иначе снимаем: почту могли поменять)."""
        user = await self._repo.user_by_email(client.email) if client.email else None
        client.user_id = user.id if user else None

    async def _ensure_unique(
        self, phone_normalized: str | None, email: str | None, *, except_id: uuid.UUID | None = None
    ) -> None:
        """Дубль телефона (в любом написании) или почты это 409; id существующего клиента в тексте ошибки."""
        if phone_normalized:
            found = await self._repo.find_by_phone(phone_normalized)
            if found is not None and found.id != except_id:
                raise ConflictError(f"Клиент с таким телефоном уже есть: {found.id}")
        if email:
            found = await self._repo.find_by_email(email)
            if found is not None and found.id != except_id:
                raise ConflictError(f"Клиент с такой почтой уже есть: {found.id}")

    async def create_client(self, data: ClientCreate, user: User) -> ClientCard:
        email = str(data.email).lower() if data.email else None
        phone_normalized = normalize_phone(data.phone)
        if phone_normalized is None and email is None:
            raise AppError("Укажите телефон или email клиента", status_code=422)
        await self._ensure_unique(phone_normalized, email)
        client = RepairClient(
            name=data.name,
            phone=data.phone,
            phone_normalized=phone_normalized,
            email=email,
            source=RepairClientSource.MANUAL,
            source_note=data.source_note,
            comment=data.comment,
            created_by=user.id,
        )
        await self._link_account(client)
        self._session.add(client)
        try:
            await self._session.commit()
        except IntegrityError as exc:  # два одновременных запроса с одним телефоном
            await self._session.rollback()
            raise ConflictError("Клиент с таким телефоном уже есть") from exc
        log.info("repair_client_created", client_id=str(client.id))
        return await self.get_client(client.id)

    async def update_client(self, client_id: uuid.UUID, data: ClientUpdate) -> ClientCard:
        client = await self._repo.get_client(client_id)
        if client is None:
            raise NotFoundError("Клиент не найден")
        changes = data.model_dump(exclude_unset=True)
        # Новые значения считаем в локальных переменных и проверяем ДО присвоения: иначе автосброс сессии при проверке
        # уникальности отправил бы в БД UPDATE с дублем, и вместо понятной ошибки 409 было бы нарушение ограничения.
        phone = changes.get("phone", client.phone)
        phone_normalized = normalize_phone(phone)
        email = (
            (str(changes["email"]).lower() if changes["email"] else None)
            if "email" in changes
            else client.email
        )
        if phone_normalized is None and email is None:
            raise AppError("У клиента должен остаться телефон или email", status_code=422)
        await self._ensure_unique(phone_normalized, email, except_id=client_id)
        if changes.get("name") is not None:
            client.name = changes["name"]
        client.phone, client.phone_normalized, client.email = phone, phone_normalized, email
        if "source_note" in changes:
            client.source_note = changes["source_note"]
        if "comment" in changes:
            client.comment = changes["comment"]
        await self._link_account(client)
        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError("Клиент с таким телефоном уже есть") from exc
        log.info("repair_client_updated", client_id=str(client_id), fields=sorted(changes))
        return await self.get_client(client_id)

    async def create_job(self, client_id: uuid.UUID, data: JobCreate, user: User) -> JobOut:
        if await self._repo.get_client(client_id) is None:
            raise NotFoundError("Клиент не найден")
        job = RepairJob(
            client_id=client_id,
            status=RepairJobStatus.IN_PROGRESS,
            vehicle=data.vehicle,
            injector=data.injector,
            problem=data.problem,
            created_by=user.id,
        )
        self._session.add(job)
        await self._session.commit()
        log.info("repair_job_created", client_id=str(client_id), job_id=str(job.id))
        return _job_out(job)

    # ----------------------------------------------------------------------------------- ремонт: статусы и правки
    async def _job_or_404(self, job_id: uuid.UUID) -> RepairJob:
        job = await self._repo.get_job(job_id)
        if job is None:
            raise NotFoundError("Ремонт не найден")
        return job

    async def update_job(self, job_id: uuid.UUID, data: JobUpdate) -> JobOut:
        """Описание работ и проблема. Править можно и закрытый ремонт (исправить опечатку); сумма отдельным методом."""
        job = await self._job_or_404(job_id)
        changes = data.model_dump(exclude_unset=True)
        if "works_description" in changes:
            job.works_description = changes["works_description"]
        if changes.get("problem") is not None:  # null означает «не менять»: проблема обязательна
            job.problem = changes["problem"]
        await self._session.commit()
        # updated_at обновляется на стороне БД (onupdate): перечитываем строку, иначе обращение к полю в async-сессии упадёт.
        await self._session.refresh(job)
        log.info("repair_job_updated", job_id=str(job_id), fields=sorted(changes))
        return _job_out(job)

    async def set_price(self, job_id: uuid.UUID, data: JobPrice) -> JobOut:
        """Сумма ремонта (у отменённого сумма платной диагностики). Только администратор (проверка на роутере)."""
        job = await self._job_or_404(job_id)
        job.price_kopecks = data.price_kopecks
        await self._session.commit()
        await self._session.refresh(job)  # см. update_job: updated_at меняет БД
        log.info("repair_job_price_set", job_id=str(job_id))
        return _job_out(job)

    async def complete_job(self, job_id: uuid.UUID) -> JobOut:
        return await self._close_job(job_id, RepairJobStatus.DONE, {})

    async def cancel_job(self, job_id: uuid.UUID, data: JobCancel) -> JobOut:
        return await self._close_job(
            job_id,
            RepairJobStatus.CANCELLED,
            {"cancel_reason": data.reason, "cancel_comment": data.comment},
        )

    async def _close_job(
        self, job_id: uuid.UUID, target: RepairJobStatus, extra: dict[str, Any]
    ) -> JobOut:
        """Переход IN_PROGRESS -> target условным UPDATE: из одновременных нажатий сработает одно.

        Повтор того же перехода безопасен (возвращается текущий ремонт), переход в другой итоговый статус это 409.
        """
        result = await self._session.execute(
            update(RepairJob)
            .where(RepairJob.id == job_id, RepairJob.status.in_(sources_for(target)))
            .values(status=target, closed_at=func.now(), **extra)
            .returning(RepairJob)
        )
        job = result.scalar_one_or_none()
        if job is None:
            await self._session.rollback()
            existing = await self._job_or_404(job_id)
            if existing.status == target:
                return _job_out(existing)  # повторное нажатие: уже сделано
            raise InvalidRepairTransitionError(existing.status, target)
        # Заявка с сайта закрывается вместе с ремонтом: IN_PROGRESS -> DONE (условно, чтобы не трогать чужие статусы).
        if job.repair_request_id is not None:
            await self._session.execute(
                update(RepairRequest)
                .where(
                    RepairRequest.id == job.repair_request_id,
                    RepairRequest.status == RepairStatus.IN_PROGRESS,
                )
                .values(status=RepairStatus.DONE)
            )
        if target is RepairJobStatus.DONE:
            # В той же транзакции (outbox): письмо «ремонт готов» уйдёт, только если ремонт действительно закрыт.
            await self._events.publish("repair.completed", {"job_id": str(job_id)})
        await self._session.commit()
        log.info(
            "repair_job_status_changed",
            job_id=str(job_id),
            client_id=str(job.client_id),
            status=target.value,
        )
        return _job_out(job)

    # ----------------------------------------------------------------------------------- заявки
    async def _transition_request(
        self, request_id: uuid.UUID, target: RepairStatus
    ) -> RepairRequest:
        """Условный UPDATE NEW -> target: сработает только для одной из одновременных попыток.

        Нет строки: заявки нет (404) или она уже принята, отклонена или закрыта (409, с id ремонта, если он есть).
        """
        result = await self._session.execute(
            update(RepairRequest)
            .where(RepairRequest.id == request_id, RepairRequest.status == RepairStatus.NEW)
            .values(status=target)
            .returning(RepairRequest)
        )
        request = result.scalar_one_or_none()
        if request is not None:
            return request
        await self._session.rollback()
        existing = await self._repo.get_request_with_job(request_id)
        if existing is None:
            raise NotFoundError("Заявка не найдена")
        _, job_id, _ = existing
        suffix = f" (ремонт {job_id})" if job_id else ""
        raise ConflictError(f"Заявка уже обработана: статус {existing[0].status.value}{suffix}")

    async def process_part_request(self, request_id: uuid.UUID) -> None:
        """Заявка на товар обработана (менеджер связался с клиентом): NEW -> DONE. Ремонт и клиента не создаём."""
        await self._require_kind(
            request_id, RequestKind.PART, "Только заявку на товар можно отметить обработанной"
        )
        await self._transition_request(request_id, RepairStatus.DONE)
        await self._session.commit()
        log.info("part_request_processed", request_id=str(request_id))

    async def _require_kind(self, request_id: uuid.UUID, kind: RequestKind, message: str) -> None:
        existing = await self._repo.get_request_with_job(request_id)
        if existing is None:
            raise NotFoundError("Заявка не найдена")
        if existing[0].kind != kind:
            raise ConflictError(message)

    async def reject_request(self, request_id: uuid.UUID) -> None:
        await self._transition_request(request_id, RepairStatus.REJECTED)
        await self._session.commit()
        log.info("repair_request_rejected", request_id=str(request_id))

    async def accept_request(self, request_id: uuid.UUID, edits: AcceptIn, user: User) -> AcceptOut:
        """Принимает заявку одной транзакцией: статус, клиент (найденный или новый), ремонт."""
        await self._require_kind(
            request_id,
            RequestKind.REPAIR,
            "Заявка на товар не превращается в ремонт: отметьте её обработанной",
        )
        request = await self._transition_request(request_id, RepairStatus.IN_PROGRESS)

        # Данные для клиента и ремонта: правки из тела важнее данных заявки. Саму заявку (кроме статуса) не меняем.
        name = edits.name or request.name
        phone = edits.phone or request.phone
        email_raw = str(edits.email) if edits.email else request.email
        email = email_raw.lower() if email_raw else None
        phone_normalized = normalize_phone(phone)
        vehicle = edits.vehicle or request.vehicle or ""
        injector = edits.injector if edits.injector is not None else request.injector
        problem = edits.problem or request.description or ""

        client = await self._find_or_create_client(
            name, phone, phone_normalized, email, user, by_staff=request.created_by is not None
        )
        if client.user_id is None and client.email:
            await self._link_account(client)

        job = RepairJob(
            client_id=client.id,
            repair_request_id=request.id,
            status=RepairJobStatus.IN_PROGRESS,
            vehicle=vehicle,
            injector=injector,
            problem=problem,
            created_by=user.id,
        )
        self._session.add(job)
        try:
            await self._session.commit()
        except IntegrityError as exc:  # UNIQUE(repair_request_id): заявку уже превратили в ремонт
            await self._session.rollback()
            raise ConflictError("Заявка уже принята") from exc
        log.info(
            "repair_request_accepted",
            request_id=str(request_id),
            client_id=str(client.id),
            job_id=str(job.id),
        )
        item = (await self._client_items([client]))[0]
        return AcceptOut(client=item, job=_job_out(job))

    async def _find_or_create_client(
        self,
        name: str,
        phone: str | None,
        phone_normalized: str | None,
        email: str | None,
        user: User,
        *,
        by_staff: bool,
    ) -> RepairClient:
        """Клиент по телефону, а без телефона по почте; нет такого, создаём. Повторный клиент получает ещё один ремонт
        в той же карточке, а не дубль."""
        found: RepairClient | None = None
        if phone_normalized:
            found = await self._repo.find_by_phone(phone_normalized)
        if found is None and email:
            found = await self._repo.find_by_email(email)
        if found is not None:
            return found
        values: dict[str, Any] = {
            "id": uuid.uuid4(),
            "name": name,
            "phone": phone,
            "phone_normalized": phone_normalized,
            "email": email,
            "source": RepairClientSource.MANUAL if by_staff else RepairClientSource.SITE_REQUEST,
            "created_by": user.id,
        }
        stmt = insert(RepairClient).values(**values)
        if phone_normalized:
            # Параллельный приём заявок того же человека: проигравший не падает, а берёт созданную запись.
            stmt = stmt.on_conflict_do_nothing(
                index_elements=["phone_normalized"],
                index_where=RepairClient.phone_normalized.is_not(None),
            )
        await self._session.execute(stmt.returning(RepairClient.id))
        # expire_on_commit=False: выбираем свежую строку явно, а не из кэша сессии.
        created = (
            await self._repo.find_by_phone(phone_normalized)
            if phone_normalized
            else await self._session.get(RepairClient, values["id"])
        )
        if created is None:  # не должно случаться: строка либо наша, либо чужая с тем же телефоном
            raise ConflictError("Не удалось создать клиента, повторите приём заявки")
        return created
