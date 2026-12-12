"""Приём заявок с сайта: на ремонт и на товар."""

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
from app.modules.repair.schemas import PartRequestIn, RepairRequestIn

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
        self, data: RepairRequestIn, key: str, client_ip: str
    ) -> tuple[int, dict[str, Any]]:
        """Заявка на ремонт. Возвращает (HTTP-статус, тело): 201 создана, 200 повтор того же запроса."""
        return await self._accept(
            RequestKind.REPAIR,
            key,
            client_ip,
            data.website,
            fingerprint(
                data.name, data.phone, data.email, data.vehicle, data.injector, data.description
            ),
            {
                "name": data.name,
                "phone": data.phone,
                "email": data.email,
                "vehicle": data.vehicle,
                "injector": data.injector,
                "description": data.description,
            },
        )

    async def submit_part(
        self, data: PartRequestIn, key: str, client_ip: str
    ) -> tuple[int, dict[str, Any]]:
        """Заявка на товар. Тот же порядок, что у ремонта: лимит, ловушка, идемпотентная вставка, событие."""
        values: dict[str, Any] = {
            "name": data.name,
            "phone": data.phone,
            "email": data.email,
            "vehicle": data.vehicle,
            "description": data.comment,
            "quantity": data.quantity,
            "injector_id": data.injector_id,
            "part_article": data.part_article,
            "part_manufacturer": data.part_manufacturer,
            "part_name": data.part_name,
        }
        if data.injector_id is not None and not data.website:
            # Заявку на снятый с продажи или несуществующий товар не принимаем: страница заявки для него и так 404.
            active = await self._session.scalar(
                select(Injector.id).where(
                    Injector.id == data.injector_id, Injector.is_active.is_(True)
                )
            )
            if active is None:
                raise NotFoundError("Товар не найден")
        return await self._accept(
            RequestKind.PART,
            key,
            client_ip,
            data.website,
            fingerprint(
                "part",
                data.name,
                data.phone,
                data.email,
                data.injector_id,
                data.part_article,
                data.part_manufacturer,
                data.part_name,
                data.quantity,
                data.vehicle,
                data.comment,
            ),
            values,
        )

    async def _accept(
        self,
        kind: RequestKind,
        key: str,
        client_ip: str,
        honeypot: str,
        request_hash: str,
        values: dict[str, Any],
    ) -> tuple[int, dict[str, Any]]:
        s = self._settings
        await self._limiter.check(
            f"repair:ip:{client_ip}", s.repair_ip_limit, s.repair_window_seconds
        )

        if honeypot:
            # Бот заполнил скрытое поле. Отвечаем так же, как при успехе, чтобы он не понял, что его заметили
            # и не подстроился; в базу и в письма такая заявка не попадает.
            log.warning("repair_honeypot_triggered", kind=kind.value)
            return 201, {"id": str(uuid.uuid4()), "status": RepairStatus.NEW.value}

        consent_at, consent_version = consent_now()
        # Атомарно: либо вставили новую заявку, либо ключ уже занят (повтор или одновременный дубль).
        inserted = await self._session.execute(
            pg_insert(RepairRequest)
            .values(
                id=uuid.uuid4(),
                idempotency_key=key,
                request_hash=request_hash,
                status=RepairStatus.NEW,
                kind=kind,
                consent_at=consent_at,
                consent_version=consent_version,
                **values,
            )
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
            .returning(RepairRequest.id)
        )
        request_id = inserted.scalar_one_or_none()
        if request_id is not None:
            # Событие и заявка попадают в БД одной транзакцией (outbox). В событии только id: контакты
            # клиента не нужно гонять через брокер, обработчик прочитает их и тип заявки из БД.
            await self._events.publish("repair.requested", {"request_id": str(request_id)})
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
