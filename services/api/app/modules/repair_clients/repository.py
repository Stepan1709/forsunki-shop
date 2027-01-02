"""Весь SQL модуля клиентов на ремонт."""

import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast

from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    case,
    func,
    literal,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.garage.models import UserVehicle
from app.modules.repair.models import RepairRequest, RepairStatus, RequestKind
from app.modules.repair_clients.models import RepairClient, RepairJob
from app.modules.repair_clients.utils import phone_fragment
from app.modules.users.models import User, UserRole

QueryKind = Literal["email", "phone", "name"]
_PHONE_QUERY = re.compile(r"[0-9+()\-\s]+")
MIN_QUERY_LENGTH = 3


@dataclass(frozen=True)
class Query:
    """Разобранный поисковый запрос: что ищем (почту, фрагмент телефона или имя) и по какому значению."""

    kind: QueryKind
    value: str  # email в нижнем регистре, фрагмент телефона (цифры) или исходный текст имени


def parse_query(raw: str) -> Query | None:
    """Тип запроса: есть `@` это почта; иначе 3 и более цифр без букв это телефон; иначе имя."""
    text = raw.strip()
    if len(text) < MIN_QUERY_LENGTH:
        return None
    if "@" in text:
        return Query("email", text.lower())
    digits = re.sub(r"\D", "", text)
    if len(digits) >= MIN_QUERY_LENGTH and _PHONE_QUERY.fullmatch(text):
        return Query("phone", phone_fragment(digits))
    return Query("name", text)


def request_phone_normalized() -> ColumnElement[str]:
    """Телефон заявки в виде 7XXXXXXXXXX. В repair_requests его нормализованного столбца нет (таблицу не меняем),
    поэтому приводим выражением SQL с той же логикой, что у normalize_phone."""
    digits = func.regexp_replace(RepairRequest.phone, r"\D", "", "g")
    return case(
        (
            and_(func.length(digits) == 11, func.left(digits, 1) == "8"),
            literal("7") + func.substr(digits, 2),
        ),
        (func.length(digits) == 10, literal("7") + digits),
        else_=digits,
    )


def client_filter(query: Query) -> ColumnElement[bool]:
    if query.kind == "email":
        return func.lower(RepairClient.email).contains(query.value, autoescape=True)
    if query.kind == "phone":
        return RepairClient.phone_normalized.contains(query.value, autoescape=True)
    return RepairClient.name.icontains(query.value, autoescape=True)


def request_filter(query: Query) -> ColumnElement[bool]:
    if query.kind == "email":
        return func.lower(RepairRequest.email).contains(query.value, autoescape=True)
    if query.kind == "phone":
        return request_phone_normalized().contains(query.value, autoescape=True)
    return RepairRequest.name.icontains(query.value, autoescape=True)


def account_filter(query: Query) -> ColumnElement[bool]:
    """Почта есть у каждого аккаунта, поэтому часть почты находит его при любом запросе."""
    by_email = User.email.contains(query.value.lower(), autoescape=True)
    if query.kind == "phone":
        return or_(by_email, User.phone_normalized.contains(query.value, autoescape=True))
    if query.kind == "name":
        return or_(by_email, User.name.icontains(query.value, autoescape=True))
    return by_email


def after_cursor[*Ts](
    stmt: Select[*Ts], created_col: Any, id_col: Any, cursor: tuple[datetime, uuid.UUID] | None
) -> Select[*Ts]:
    """Keyset-пагинация в порядке `created_at DESC, id`: дальше идут строки, которые позже по этому порядку."""
    if cursor is None:
        return stmt
    created_at, row_id = cursor
    return stmt.where(
        or_(created_col < created_at, and_(created_col == created_at, id_col > row_id))
    )


class RepairClientsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ------------------------------------------------------------------------------------ клиенты
    async def get_client(self, client_id: uuid.UUID) -> RepairClient | None:
        return await self._session.get(RepairClient, client_id)

    async def find_by_phone(self, phone_normalized: str) -> RepairClient | None:
        stmt = select(RepairClient).where(RepairClient.phone_normalized == phone_normalized)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def find_by_email(self, email: str) -> RepairClient | None:
        stmt = (
            select(RepairClient)
            .where(func.lower(RepairClient.email) == email.lower())
            .order_by(RepairClient.created_at, RepairClient.id)
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def user_by_email(self, email: str) -> User | None:
        # Почта аккаунтов хранится в нижнем регистре: точное сравнение идёт по уникальному индексу.
        stmt = select(User).where(User.email == email.lower())
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def list_clients(
        self,
        query: Query | None,
        cursor: tuple[datetime, uuid.UUID] | None,
        limit: int,
    ) -> list[RepairClient]:
        stmt = select(RepairClient)
        if query is not None:
            stmt = stmt.where(client_filter(query))
        stmt = after_cursor(stmt, RepairClient.created_at, RepairClient.id, cursor)
        stmt = stmt.order_by(RepairClient.created_at.desc(), RepairClient.id).limit(limit)
        return list((await self._session.execute(stmt)).scalars())

    async def jobs_summary(
        self, client_ids: list[uuid.UUID]
    ) -> tuple[dict[uuid.UUID, int], dict[uuid.UUID, RepairJob]]:
        """Сколько ремонтов у каждого клиента и последний ремонт (для списков, одним запросом на всю страницу)."""
        if not client_ids:
            return {}, {}
        counts = {
            row[0]: int(row[1])
            for row in await self._session.execute(
                select(RepairJob.client_id, func.count())
                .where(RepairJob.client_id.in_(client_ids))
                .group_by(RepairJob.client_id)
            )
        }
        latest_rows = await self._session.execute(
            select(RepairJob)
            .where(RepairJob.client_id.in_(client_ids))
            .ext(distinct_on(RepairJob.client_id))
            .order_by(RepairJob.client_id, RepairJob.created_at.desc(), RepairJob.id)
        )
        latest = {job.client_id: job for job in latest_rows.scalars()}
        return counts, latest

    async def get_job(self, job_id: uuid.UUID) -> RepairJob | None:
        return await self._session.get(RepairJob, job_id)

    async def jobs_of_client(self, client_id: uuid.UUID) -> list[RepairJob]:
        stmt = (
            select(RepairJob)
            .where(RepairJob.client_id == client_id)
            .order_by(RepairJob.created_at.desc(), RepairJob.id)
        )
        return list((await self._session.execute(stmt)).scalars())

    # ------------------------------------------------------------------------------------ заявки
    def _requests_stmt(self) -> Select[RepairRequest, uuid.UUID | None, uuid.UUID | None]:
        stmt = select(RepairRequest, RepairJob.id, RepairJob.client_id).outerjoin(
            RepairJob, RepairJob.repair_request_id == RepairRequest.id
        )
        return cast("Select[RepairRequest, uuid.UUID | None, uuid.UUID | None]", stmt)

    async def list_requests(
        self,
        status: RepairStatus | None,
        kind: RequestKind | None,
        cursor: tuple[datetime, uuid.UUID] | None,
        limit: int,
    ) -> list[tuple[RepairRequest, uuid.UUID | None, uuid.UUID | None]]:
        stmt = self._requests_stmt()
        if status is not None:
            stmt = stmt.where(RepairRequest.status == status)
        if kind is not None:
            stmt = stmt.where(RepairRequest.kind == kind)
        stmt = after_cursor(stmt, RepairRequest.created_at, RepairRequest.id, cursor)
        stmt = stmt.order_by(RepairRequest.created_at.desc(), RepairRequest.id).limit(limit)
        return [(r[0], r[1], r[2]) for r in await self._session.execute(stmt)]

    async def unaccepted_requests(
        self, query: Query, limit: int
    ) -> list[tuple[RepairRequest, uuid.UUID | None, uuid.UUID | None]]:
        """Заявки, подходящие под запрос и ещё не ставшие ремонтом (по ним ещё нет клиента в учёте)."""
        stmt = (
            self._requests_stmt()
            .where(
                RepairJob.id.is_(None),  # левое соединение пустое: ремонта по заявке ещё нет
                RepairRequest.kind
                == RequestKind.REPAIR,  # заявка на товар клиента на ремонт не создаёт
                request_filter(query),
            )
            .order_by(RepairRequest.created_at.desc(), RepairRequest.id)
            .limit(limit)
        )
        return [(r[0], r[1], r[2]) for r in await self._session.execute(stmt)]

    async def get_request_with_job(
        self, request_id: uuid.UUID
    ) -> tuple[RepairRequest, uuid.UUID | None, uuid.UUID | None] | None:
        stmt = self._requests_stmt().where(RepairRequest.id == request_id)
        row = (await self._session.execute(stmt)).first()
        return (row[0], row[1], row[2]) if row else None

    # ------------------------------------------------------------------------------------ аккаунты
    async def list_accounts(
        self,
        query: Query | None,
        cursor: tuple[datetime, uuid.UUID] | None,
        limit: int,
    ) -> list[User]:
        stmt = select(User).where(User.role == UserRole.CUSTOMER)
        if query is not None:
            stmt = stmt.where(account_filter(query))
        stmt = after_cursor(stmt, User.created_at, User.id, cursor)
        stmt = stmt.order_by(User.created_at.desc(), User.id).limit(limit)
        return list((await self._session.execute(stmt)).scalars())

    async def accounts_of(self, clients: list[RepairClient]) -> list[User]:
        """Аккаунты клиентов: по сохранённой связи или по той же почте (зарегистрировался позже)."""
        ids = [c.user_id for c in clients if c.user_id]
        emails = [c.email for c in clients if c.email]
        stmt = select(User).where(or_(User.id.in_(ids), User.email.in_(emails)))
        return list((await self._session.execute(stmt)).scalars())

    async def garage_of(self, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
        """Автомобили из профилей одной строкой, как в форме заявки."""
        stmt = select(UserVehicle).where(UserVehicle.user_id.in_(user_ids)).order_by(UserVehicle.id)
        found: dict[uuid.UUID, list[str]] = {}
        for car in await self._session.scalars(stmt):
            engine = car.engine.name if car.engine else car.engine_text
            title = f"{car.make} {car.model}" + (f" ({engine})" if engine else "")
            found.setdefault(car.user_id, []).append(title[:200])
        return found

    async def job_vehicles(self, client_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
        stmt = (
            select(RepairJob.client_id, RepairJob.vehicle)
            .where(RepairJob.client_id.in_(client_ids))
            .order_by(RepairJob.created_at.desc())
        )
        found: dict[uuid.UUID, list[str]] = {}
        for client_id, vehicle in await self._session.execute(stmt):
            found.setdefault(client_id, []).append(vehicle)
        return found
