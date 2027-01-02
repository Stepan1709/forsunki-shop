"""Приём заявок на ремонт и на товар: с сайта и от сотрудника, которому клиент позвонил."""

import uuid
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.consent import consent_now
from app.core.errors import AppError, ConflictError, NotFoundError
from app.core.events import EventSink
from app.core.idempotency import fingerprint
from app.core.ratelimit import RateLimiter
from app.modules.catalog.models import Injector
from app.modules.repair.models import RepairRequest, RepairStatus, RequestKind
from app.modules.repair.schemas import PartData, PartRequestIn, RepairData, RepairRequestIn
from app.modules.users.models import User

log = structlog.get_logger("repair")


class RepairService:
    def __init__(
        self, session: AsyncSession, settings: Settings, limiter: RateLimiter, events: EventSink
    ) -> None:
        self._session = session
        self._settings = settings
        self._limiter = limiter
        self._events = events

    async def submit(
        self, data: RepairRequestIn | PartRequestIn, key: str, client_ip: str
    ) -> tuple[int, dict[str, Any]]:
        """Заявка с сайта. Возвращает (HTTP-статус, тело): 201 создана, 200 повтор того же запроса."""
        s = self._settings
        await self._limiter.check(
            f"repair:ip:{client_ip}", s.repair_ip_limit, s.repair_window_seconds
        )
        if data.website:
            # Бот заполнил скрытое поле. Отвечаем так же, как при успехе, чтобы он не понял, что его заметили
            # и не подстроился; в базу и в письма такая заявка не попадает.
            log.warning("repair_honeypot_triggered", kind=_kind(data).value)
            return 201, {"id": str(uuid.uuid4()), "status": RepairStatus.NEW.value}
        consent_at, consent_version = consent_now()
        return await self._create(
            data, key, {"consent_at": consent_at, "consent_version": consent_version}
        )

    async def create_by_staff(
        self, data: RepairData | PartData, key: str, staff: User
    ) -> tuple[int, dict[str, Any]]:
        """Заявка, которую сотрудник записал со слов клиента: без лимита по адресу, ловушки и галочки согласия."""
        return await self._create(data, key, {"created_by": staff.id})

    async def _create(
        self, data: RepairData | PartData, key: str, origin: dict[str, Any]
    ) -> tuple[int, dict[str, Any]]:
        kind = _kind(data)
        values = data.model_dump(exclude={"website", "consent", "comment"})
        if isinstance(data, PartData):
            values["description"] = data.comment
            await self._check_product(data.injector_id)
        request_hash = fingerprint(kind.value, *(values[k] for k in sorted(values)))
        # Атомарно: либо вставили новую заявку, либо ключ уже занят (повтор или одновременный дубль).
        inserted = await self._session.execute(
            pg_insert(RepairRequest)
            .values(
                id=uuid.uuid4(),
                idempotency_key=key,
                request_hash=request_hash,
                status=RepairStatus.NEW,
                kind=kind,
                **origin,
                **values,
            )
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
            .returning(RepairRequest.id)
        )
        request_id = inserted.scalar_one_or_none()
        if request_id is not None:
            # Событие и заявка попадают в БД одной транзакцией (outbox). В событии только id: контакты
            # клиента не нужно гонять через брокер, обработчик прочитает их и тип заявки из БД.
            event = {"request_id": str(request_id)}
            if "created_by" in origin:
                event["created_by"] = str(
                    origin["created_by"]
                )  # автору о его же заявке не сообщаем
            await self._events.publish("repair.requested", event)
            await self._session.commit()
            log.info("repair_requested", request_id=str(request_id), kind=kind.value)
            return 201, {"id": str(request_id), "status": RepairStatus.NEW.value}

        existing = (
            await self._session.execute(
                select(RepairRequest).where(RepairRequest.idempotency_key == key)
            )
        ).scalar_one_or_none()
        if existing is None:
            raise ConflictError("Повторите запрос")
        if existing.request_hash != request_hash:
            raise AppError("Idempotency-Key уже использован для другой заявки", status_code=422)
        return 200, {"id": str(existing.id), "status": existing.status.value}

    async def _check_product(self, injector_id: int | None) -> None:
        """Заявку на снятый с продажи или несуществующий товар не принимаем: страница заявки для него и так 404."""
        if injector_id is None:
            return
        active = await self._session.scalar(
            select(Injector.id).where(Injector.id == injector_id, Injector.is_active.is_(True))
        )
        if active is None:
            raise NotFoundError("Товар не найден")


def _kind(data: RepairData | PartData) -> RequestKind:
    return RequestKind.PART if isinstance(data, PartData) else RequestKind.REPAIR
