"""Чтение базы знаний по технике: выбор модели и двигателя, детали двигателя, поиск номера."""

import re
from collections import defaultdict
from collections.abc import Collection

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.modules.catalog.models import Injector
from app.modules.catalog.repository import normalize_oem
from app.modules.vehicles.models import EnginePart, PartKind, VehicleModel
from app.modules.vehicles.repository import VehicleRepository
from app.modules.vehicles.russian_names import make_search, model_search
from app.modules.vehicles.schemas import (
    CrossNumberOut,
    EnginePartOut,
    EnginePartsOut,
    KnownNumberOut,
    MakeOut,
    ModelEngineOut,
    PartProductOut,
    VehicleModelOut,
)

_KIND_ORDER = {kind.value: n for n, kind in enumerate(PartKind)}
_ENGINES_SHOWN = 5


def model_title(model: VehicleModel) -> str:
    return " ".join(x for x in (model.model, model.generation) if x)


class VehicleService:
    def __init__(self, session: AsyncSession) -> None:
        self._repo = VehicleRepository(session)

    async def makes(self) -> list[MakeOut]:
        return [MakeOut(name=m, search=make_search(m)) for m in await self._repo.makes()]

    async def models(self, make: str) -> list[VehicleModelOut]:
        return [
            VehicleModelOut(
                id=m.id,
                title=(title := model_title(m)),
                search=model_search(title),
                year_from=m.year_from,
                year_to=m.year_to,
            )
            for m in await self._repo.models(make)
        ]

    async def model_engines(self, model_id: int) -> list[ModelEngineOut]:
        if await self._repo.get_model(model_id) is None:
            raise NotFoundError("Модель не найдена")
        engines: dict[int, ModelEngineOut] = {}
        for engine_id, name, trade_name in await self._repo.model_engines(model_id):
            engine = engines.setdefault(
                engine_id, ModelEngineOut(id=engine_id, name=name, trade_names=[])
            )
            if trade_name and trade_name not in engine.trade_names:
                engine.trade_names.append(trade_name)
        return list(engines.values())

    async def parts(self, engine_id: int, model: VehicleModel | None = None) -> EnginePartsOut:
        """Детали двигателя. Номера, у которых в каталоге названа модель покупателя, идут первыми."""
        engine = await self._repo.get_engine(engine_id)
        if engine is None:
            raise NotFoundError("Двигатель не найден")
        rows = await self._repo.engine_parts(engine_id)
        numbers = {r.part_normalized for r in rows}
        aliases = _aliases(rows)

        crosses: dict[str, list[CrossNumberOut]] = defaultdict(list)
        products: dict[str, list[Injector]] = defaultdict(list)
        if numbers:
            for c in await self._repo.cross_numbers(numbers):
                crosses[c.part_normalized].append(
                    CrossNumberOut(brand=c.oe_brand, number=c.oe_number)
                )
            for p in await self._repo.products(numbers):
                products[p.oem_normalized].append(p)

        hidden = {alias.part_normalized for group in aliases.values() for alias in group}
        main = [r for r in rows if r.part_normalized not in hidden]
        named = _model_pattern(model)
        parts = []
        for row in main:
            same = [row, *aliases.get(row.part_normalized, [])]
            is_injector = row.kind == PartKind.INJECTOR
            parts.append(
                EnginePartOut(
                    kind=row.kind,
                    manufacturer=row.manufacturer,
                    part_number=row.part_number,
                    other_numbers=[a.part_number for a in same[1:]],
                    fits_note=_note_without_known_numbers(row, crosses[row.part_normalized]),
                    for_model=bool(named and row.fits_note and named.search(row.fits_note)),
                    is_original=row.is_original,
                    replaced_by=row.replaced_by,
                    for_part=None if is_injector else row.parent_part_number,
                    oe_numbers=[c for a in same for c in crosses[a.part_normalized]],
                    products=[
                        PartProductOut.model_validate(p)
                        for a in same
                        for p in products[a.part_normalized]
                    ],
                )
            )
        parts.sort(key=lambda p: (_KIND_ORDER[p.kind], not p.is_original, not p.for_model))
        return EnginePartsOut(
            engine_id=engine.id,
            engine_name=engine.name,
            several_injectors=_several_injectors(parts),
            parts=parts,
        )

    async def find_number(self, number: str) -> list[KnownNumberOut]:
        normalized = normalize_oem(number)
        if len(normalized) < 5:  # короткий номер совпал бы случайно
            return []
        engines: dict[tuple[str, str, str], list[str]] = defaultdict(list)
        for part, engine_name in await self._repo.find_number(normalized):
            engines[part.kind, part.manufacturer, part.part_number].append(engine_name)
        # Один номер автопроизводителя часто ведёт к нескольким обозначениям одной детали: это один ответ, а не три.
        found: dict[tuple[str, tuple[str, ...]], KnownNumberOut] = {}
        for (kind, manufacturer, part_number), names in engines.items():
            known = found.setdefault(
                (kind, tuple(names)),
                KnownNumberOut(
                    kind=kind,
                    manufacturer=manufacturer,
                    part_numbers=[],
                    engines=names[:_ENGINES_SHOWN],
                ),
            )
            known.part_numbers.append(part_number)
        return list(found.values())


def _aliases(rows: list[EnginePart]) -> dict[str, list[EnginePart]]:
    """Вторые номера той же форсунки: строка-форсунка, у которой указан основной номер из этого же списка."""
    injectors = {r.part_normalized for r in rows if r.kind == PartKind.INJECTOR}
    result: dict[str, list[EnginePart]] = defaultdict(list)
    for row in rows:
        if row.kind == PartKind.INJECTOR and row.parent_part_number:
            parent = normalize_oem(row.parent_part_number)
            if parent in injectors and parent != row.part_normalized:
                result[parent].append(row)
    return result


def _several_injectors(parts: list[EnginePartOut]) -> bool:
    """Можно ли назвать одну форсунку: она единственная или только у неё названа модель покупателя."""
    injectors = [
        p for p in parts if p.kind == PartKind.INJECTOR and p.is_original and not p.replaced_by
    ]
    return len(injectors) > 1 and sum(p.for_model for p in injectors) != 1


def _model_pattern(model: VehicleModel | None) -> re.Pattern[str] | None:
    """Как модель покупателя может быть названа в примечании каталога: «E60», «W906», «Golf V», «PC200-8»."""
    if model is None:
        return None
    codes = re.split(r"[\s/,()]+", f"{model.generation or ''} {model.body_code or ''}")
    names = {c for c in codes if len(c) > 1 and any(ch.isdigit() for ch in c)}
    # Без поколения одного названия мало: «Golf» в примечании может быть другим поколением.
    names.add(model_title(model))
    variants = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{variants})(?!\w)", re.IGNORECASE)


def _note_without_known_numbers(row: EnginePart, known: Collection[CrossNumberOut]) -> str | None:
    """Убирает из примечания «OE A6510702887», если этот номер и так показан отдельной строкой."""
    if not row.fits_note:
        return None
    numbers = {normalize_oem(n.number) for n in known}
    kept = []
    for piece in row.fits_note.split(";"):
        listed = re.split(r"[/,]", piece.strip().removeprefix("OE "))
        if piece.strip().startswith("OE ") and all(normalize_oem(n) in numbers for n in listed):
            continue
        kept.append(piece.strip())
    return "; ".join(kept) or None
