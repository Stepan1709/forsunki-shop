"""Загрузка базы знаний по технике из архива с таблицами CSV.

В архиве папки `portion-N` с пятью таблицами (`gaps.csv` со списком пробелов не загружается). Порядок работы:
  1. `parse_archive` читает и проверяет ВСЁ: формат строк, повторы, ссылки между таблицами. Ошибки собираются все сразу,
     с файлом и номером строки; при любой ошибке в БД ничего не пишется;
  2. `apply` добавляет новые строки и обновляет изменившиеся. Повторная загрузка того же файла ничего не меняет.

Строки, которых нет в новом файле, НЕ удаляются, а только считаются в отчёте: удаление двигателя тихо отвязало бы его от
автомобилей покупателей.
"""

import csv
import io
import re
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.catalog.models import Engine
from app.modules.catalog.repository import normalize_oem
from app.modules.vehicles.models import (
    Confidence,
    EnginePart,
    PartCrossNumber,
    PartKind,
    VehicleKind,
    VehicleModel,
    VehicleModelEngine,
)

MAX_UNPACKED_BYTES = 20 * 1024 * 1024  # защита от случайно подсунутого не того архива
_MEMBER = re.compile(r"(?:^|/)portion-(\d+)/(\w+)\.csv$")


class ImportDataError(Exception):
    """Файл не прошёл проверку. `problems` готовы к показу человеку."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__(f"Ошибок в файле: {len(problems)}")
        self.problems = problems


def _empty_to_none(value: object) -> object:
    return None if isinstance(value, str) and not value.strip() else value


Key = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9.\-]*$", max_length=100)]
Text = Annotated[str, Field(min_length=1, max_length=60)]
Number = Annotated[str, Field(min_length=3, max_length=64, pattern=r"[0-9A-Za-z]")]
Url = Annotated[str, Field(pattern=r"^https?://", max_length=500)]
# Пустая ячейка превращается в None до проверки, а ограничение относится только к самому значению.
_Blank = BeforeValidator(_empty_to_none)
Year = Annotated[Annotated[int, Field(ge=1950, le=2100)] | None, _Blank]
Opt20 = Annotated[Annotated[str, Field(max_length=20)] | None, _Blank]
Opt60 = Annotated[Annotated[str, Field(max_length=60)] | None, _Blank]
Opt300 = Annotated[Annotated[str, Field(max_length=300)] | None, _Blank]
Opt500 = Annotated[Annotated[str, Field(max_length=500)] | None, _Blank]
OptNumber = Annotated[Annotated[str, Field(max_length=64)] | None, _Blank]
OptUrl = Annotated[Url | None, _Blank]


class _Row(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class _Years(_Row):
    year_from: Year
    year_to: Year

    @model_validator(mode="after")
    def _order(self) -> "_Years":
        if self.year_from and self.year_to and self.year_from > self.year_to:
            raise ValueError("год начала позже года окончания")
        return self


class EngineRow(_Years):
    engine_key: Key
    brand: Text
    code: Text
    variant: Opt300
    display_name: Annotated[str, Field(min_length=2, max_length=200)]
    displacement_l: Opt20
    power_hp: Opt60
    fuel_system: Text
    system_maker: Opt60
    aliases: Opt300
    source_url: OptUrl


class VehicleRow(_Years):
    vehicle_key: Key
    make: Text
    model: Text
    generation: Opt60
    body_code: Opt60
    category: VehicleKind
    source_url: Url


class LinkRow(_Years):
    vehicle_key: Key
    engine_key: Key
    trade_name: Annotated[str, Field(max_length=60)]
    power_hp: Annotated[str, Field(max_length=60)]
    confidence: Confidence
    source_url: Url
    note: Opt500


class PartRow(_Row):
    engine_key: Key
    part_kind: PartKind
    manufacturer: Text
    part_number: Number
    actuator: Opt20
    fits_note: Opt300
    is_original: bool
    replaced_by: OptNumber
    parent_part_number: OptNumber
    confidence: Confidence
    source_url: Url
    source_url_2: OptUrl
    note: Opt500


class CrossRow(_Row):
    manufacturer: Text
    part_number: Number
    oe_brand: Text
    oe_number: Number
    confidence: Confidence
    source_url: Url


_TABLES: dict[str, type[_Row]] = {
    "engines": EngineRow,
    "vehicles": VehicleRow,
    "vehicle_engines": LinkRow,
    "engine_parts": PartRow,
    "part_numbers": CrossRow,
}


@dataclass
class VehicleData:
    engines: list[EngineRow] = field(default_factory=list)
    vehicles: list[VehicleRow] = field(default_factory=list)
    vehicle_engines: list[LinkRow] = field(default_factory=list)
    engine_parts: list[PartRow] = field(default_factory=list)
    part_numbers: list[CrossRow] = field(default_factory=list)


@dataclass
class TableReport:
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    missing_in_file: int = 0  # есть в БД, нет в файле: оставлены как есть


# ------------------------------------------------------------------------------------------ чтение и проверка
def parse_archive(content: bytes) -> VehicleData:
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile:
        raise ImportDataError(["Это не архив ZIP"]) from None
    members = [(m, info) for info in archive.infolist() if (m := _MEMBER.search(info.filename))]
    members = [(m, info) for m, info in members if m[2] in _TABLES]
    if not members:
        raise ImportDataError(["В архиве нет таблиц portion-N/*.csv"])
    if sum(info.file_size for _, info in members) > MAX_UNPACKED_BYTES:
        raise ImportDataError(["Архив слишком большой"])

    data = VehicleData()
    problems: list[str] = []
    for match, info in sorted(members, key=lambda x: (int(x[0][1]), x[0][2])):
        name = f"portion-{match[1]}/{match[2]}.csv"
        try:
            text = archive.read(info).decode("utf-8-sig")
        except UnicodeDecodeError:
            problems.append(f"{name}: кодировка не UTF-8")
            continue
        _read_table(name, text, _TABLES[match[2]], getattr(data, match[2]), problems)
    if not problems:  # со сломанными строками проверка ссылок дала бы лавину ложных ошибок
        problems = _check_links(data)
    if problems:
        raise ImportDataError(problems)
    return data


def _read_table(
    name: str, text: str, row_type: type[_Row], target: list[Any], problems: list[str]
) -> None:
    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    expected = set(row_type.model_fields)
    if set(reader.fieldnames or []) != expected:
        problems.append(f"{name}: колонки не те, нужны {', '.join(sorted(expected))}")
        return
    try:
        for raw in reader:
            line = reader.line_num
            if None in raw or None in raw.values():
                problems.append(f"{name}:{line}: число значений не равно числу колонок")
                continue
            try:
                target.append(row_type.model_validate(raw))
            except ValidationError as exc:
                for error in exc.errors():
                    column = ".".join(str(p) for p in error["loc"]) or "строка"
                    problems.append(f"{name}:{line}: {column}: {error['msg']}")
    except csv.Error as exc:
        problems.append(f"{name}:{reader.line_num}: {exc}")


def _duplicates(what: str, keys: Iterable[Any]) -> list[str]:
    seen: set[Any] = set()
    repeated = []
    for key in keys:
        if key in seen:
            repeated.append(f"{what}: повтор {key}")
        seen.add(key)
    return repeated


def _check_links(data: VehicleData) -> list[str]:
    engines = {e.engine_key for e in data.engines}
    vehicles = {v.vehicle_key for v in data.vehicles}
    problems = [
        *_duplicates("engines", (e.engine_key for e in data.engines)),
        *_duplicates("engines, название", (e.display_name for e in data.engines)),
        *_duplicates("vehicles", (v.vehicle_key for v in data.vehicles)),
        *_duplicates("vehicle_engines", (_link_key(r) for r in data.vehicle_engines)),
        *_duplicates("engine_parts", (_part_key(r) for r in data.engine_parts)),
        *_duplicates("part_numbers", (_cross_key(r) for r in data.part_numbers)),
    ]
    for link in data.vehicle_engines:
        if link.vehicle_key not in vehicles:
            problems.append(f"vehicle_engines: нет модели {link.vehicle_key}")
    used = [r.engine_key for r in data.vehicle_engines] + [r.engine_key for r in data.engine_parts]
    problems += [f"нет двигателя {key}" for key in dict.fromkeys(used) if key not in engines]
    return problems


def _link_key(r: LinkRow) -> tuple[str, str, str, str]:
    return r.vehicle_key, r.engine_key, r.trade_name, r.power_hp


def _part_key(r: PartRow) -> tuple[str, str]:
    return r.engine_key, normalize_oem(r.part_number)


def _cross_key(r: CrossRow) -> tuple[str, str, str]:
    return normalize_oem(r.part_number), r.oe_brand, normalize_oem(r.oe_number)


# ------------------------------------------------------------------------------------------ запись в БД
async def apply(session: AsyncSession, data: VehicleData) -> dict[str, TableReport]:
    """Записывает данные в текущую транзакцию. Коммит (или откат при пробном прогоне) делает вызывающий."""
    report: dict[str, TableReport] = {}

    stored = list((await session.execute(select(Engine))).scalars())
    by_name = {e.name: e for e in stored}
    engines: dict[Any, Engine] = {e.key: e for e in stored if e.key is not None}
    for row in data.engines:
        namesake = by_name.get(row.display_name)
        # Двигатель, заведённый раньше вручную под тем же названием, становится записью справочника: связи с товарами
        # и автомобилями покупателей сохраняются.
        if row.engine_key not in engines and namesake is not None and namesake.key is None:
            engines[row.engine_key] = namesake
    report["Двигатели"] = _sync(
        session,
        engines,
        ((row.engine_key, _engine_values(row)) for row in data.engines),
        lambda values: Engine(**values),
    )
    await session.flush()

    models: dict[Any, VehicleModel] = {
        m.key: m for m in (await session.execute(select(VehicleModel))).scalars()
    }
    report["Модели техники"] = _sync(
        session,
        models,
        (
            (r.vehicle_key, {"key": r.vehicle_key, **r.model_dump(exclude={"vehicle_key"})})
            for r in data.vehicles
        ),
        lambda values: VehicleModel(**values),
    )
    await session.flush()

    engine_ids = {key: e.id for key, e in engines.items()}
    model_ids = {key: m.id for key, m in models.items()}
    links: dict[Any, VehicleModelEngine] = {
        (x.vehicle_model_id, x.engine_id, x.trade_name, x.power_hp): x
        for x in (await session.execute(select(VehicleModelEngine))).scalars()
    }
    report["Двигатели моделей"] = _sync(
        session,
        links,
        (_link_values(r, model_ids, engine_ids) for r in data.vehicle_engines),
        lambda values: VehicleModelEngine(**values),
    )
    parts: dict[Any, EnginePart] = {
        (x.engine_id, x.part_normalized): x
        for x in (await session.execute(select(EnginePart))).scalars()
    }
    report["Детали"] = _sync(
        session,
        parts,
        (_part_values(r, engine_ids) for r in data.engine_parts),
        lambda values: EnginePart(**values),
    )
    crosses: dict[Any, PartCrossNumber] = {
        (x.part_normalized, x.oe_brand, x.oe_normalized): x
        for x in (await session.execute(select(PartCrossNumber))).scalars()
    }
    report["Номера автопроизводителей"] = _sync(
        session,
        crosses,
        (_cross_values(r) for r in data.part_numbers),
        lambda values: PartCrossNumber(**values),
    )
    await session.flush()
    return report


def _sync[T](
    session: AsyncSession,
    existing: dict[Any, T],
    rows: Iterable[tuple[Any, dict[str, Any]]],
    create: Callable[[dict[str, Any]], T],
) -> TableReport:
    """Добавляет новые строки и меняет отличающиеся. `existing` дополняется созданными объектами."""
    report = TableReport()
    before = set(existing)
    seen = set()
    for key, values in rows:
        seen.add(key)
        entity = existing.get(key)
        if entity is None:
            existing[key] = create(values)
            session.add(existing[key])
            report.created += 1
            continue
        changed = {k: v for k, v in values.items() if getattr(entity, k) != v}
        for name, value in changed.items():
            setattr(entity, name, value)
        if changed:
            report.updated += 1
        else:
            report.unchanged += 1
    report.missing_in_file = len(before - seen)
    return report


def _engine_values(r: EngineRow) -> dict[str, Any]:
    values = r.model_dump(exclude={"engine_key", "display_name", "displacement_l"})
    return {
        **values,
        "key": r.engine_key,
        "name": r.display_name,
        "displacement": r.displacement_l,
    }


def _link_values(
    r: LinkRow, model_ids: dict[Any, int], engine_ids: dict[Any, int]
) -> tuple[Any, dict[str, Any]]:
    model_id, engine_id = model_ids[r.vehicle_key], engine_ids[r.engine_key]
    values = r.model_dump(exclude={"vehicle_key", "engine_key"})
    return (
        (model_id, engine_id, r.trade_name, r.power_hp),
        {**values, "vehicle_model_id": model_id, "engine_id": engine_id},
    )


def _part_values(r: PartRow, engine_ids: dict[Any, int]) -> tuple[Any, dict[str, Any]]:
    engine_id, normalized = engine_ids[r.engine_key], normalize_oem(r.part_number)
    values = r.model_dump(exclude={"engine_key", "part_kind"})
    return (
        (engine_id, normalized),
        {**values, "engine_id": engine_id, "kind": r.part_kind, "part_normalized": normalized},
    )


def _cross_values(r: CrossRow) -> tuple[Any, dict[str, Any]]:
    part, _, oe = key = _cross_key(r)
    return key, {**r.model_dump(), "part_normalized": part, "oe_normalized": oe}
