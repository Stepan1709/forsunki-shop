"""Машина состояний ремонта. Чистая логика без БД (по образцу orders/state.py): её можно проверять быстро и свойствами.

    IN_PROGRESS ──► DONE
         └────────► CANCELLED

Оба итоговых статуса конечные: из них переходов нет. Недопустимый переход это ошибка 409, а не молчаливая перезапись:
иначе завершённый ремонт можно было бы «отменить» и потерять сумму и описание работ.

Платная диагностика это не отдельный статус, а CANCELLED с причиной и суммой больше нуля.
"""

from app.core.errors import AppError
from app.modules.repair_clients.models import RepairJobStatus

# Единственное место, где записано, какие переходы допустимы.
TRANSITIONS: dict[RepairJobStatus, frozenset[RepairJobStatus]] = {
    RepairJobStatus.IN_PROGRESS: frozenset({RepairJobStatus.DONE, RepairJobStatus.CANCELLED}),
    RepairJobStatus.DONE: frozenset(),
    RepairJobStatus.CANCELLED: frozenset(),
}

TERMINAL = frozenset(status for status, targets in TRANSITIONS.items() if not targets)


class InvalidRepairTransitionError(AppError):
    status_code = 409

    def __init__(self, current: RepairJobStatus, target: RepairJobStatus) -> None:
        super().__init__(f"Недопустимый переход статуса ремонта: {current} -> {target}")


def can_transition(current: RepairJobStatus, target: RepairJobStatus) -> bool:
    return target in TRANSITIONS[current]


def ensure_transition(current: RepairJobStatus, target: RepairJobStatus) -> None:
    if not can_transition(current, target):
        raise InvalidRepairTransitionError(current, target)


def sources_for(target: RepairJobStatus) -> frozenset[RepairJobStatus]:
    """Из каких статусов в `target` можно перейти: условие для `UPDATE ... WHERE status IN (...)`.

    Одна и та же таблица управляет и проверкой в коде, и условным обновлением в БД.
    """
    return frozenset(src for src, targets in TRANSITIONS.items() if target in targets)
