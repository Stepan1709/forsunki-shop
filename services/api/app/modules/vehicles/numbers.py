"""Подзапросы базы знаний для каталога. Отдельно от repository.py: зависят только от моделей, циклов импорта нет."""

from sqlalchemy import Select, select

from app.modules.catalog.models import Engine
from app.modules.vehicles.models import Confidence, EnginePart, PartCrossNumber

LOW = Confidence.LOW.value  # такие строки покупателю не показываются


def numbers_for_engine(engine_id: int) -> Select[str]:
    """Подзапрос для каталога: номера деталей, подходящих к двигателю."""
    return select(EnginePart.part_normalized).where(
        EnginePart.engine_id == engine_id, EnginePart.confidence != LOW
    )


def numbers_by_oe(fragment: str) -> Select[str]:
    """Подзапрос для поиска: номера деталей по части номера автопроизводителя."""
    return select(PartCrossNumber.part_normalized).where(
        PartCrossNumber.oe_normalized.contains(fragment, autoescape=True),
        PartCrossNumber.confidence != LOW,
    )


def engines_for_number(normalized: str) -> Select[Engine]:
    """Двигатели справочника, к которым подходит деталь с этим номером."""
    ids = select(EnginePart.engine_id).where(
        EnginePart.part_normalized == normalized, EnginePart.confidence != LOW
    )
    return select(Engine).where(Engine.id.in_(ids)).order_by(Engine.name)
