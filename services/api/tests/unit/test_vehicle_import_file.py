"""Проверка файла базы знаний по технике до записи в БД."""

from typing import Any

import pytest

from app.modules.vehicles.importer import ImportDataError, parse_archive
from tests.vehicle_data import archive, cross, engine, link, part, tables, vehicle


def problems(content: bytes) -> str:
    with pytest.raises(ImportDataError) as caught:
        parse_archive(content)
    return "\n".join(caught.value.problems)


def test_good_file_is_read_and_empty_values_become_none() -> None:
    data = parse_archive(archive(tables()))
    assert [e.engine_key for e in data.engines] == ["bmw-n47"]
    assert data.engines[0].year_to is None
    assert data.engines[0].variant is None
    assert data.engine_parts[0].is_original is True
    assert data.engine_parts[0].fits_note == "до 05.2010, 177 л.с."  # запятая внутри кавычек CSV


def test_portions_refer_to_each_other() -> None:
    second = {
        "engines": [engine("bmw-n57")],
        "vehicle_engines": [link(engine_key="bmw-n57", trade_name="330d")],
    }
    data = parse_archive(archive(tables(), second))
    assert len(data.engines) == 2
    assert len(data.vehicle_engines) == 2


@pytest.mark.parametrize(
    ("bad", "expected"),
    [
        ({"engines": [engine(year_from="207")]}, "portion-0/engines.csv:2: year_from"),
        ({"engines": [engine(year_from="2012", year_to="2007")]}, "год начала позже"),
        ({"engines": [engine("С латиницей")]}, "engine_key"),
        ({"vehicles": [vehicle(category="boat")]}, "category"),
        ({"vehicle_engines": [link(confidence="maybe")]}, "confidence"),
        ({"engine_parts": [part(source_url="javascript:alert(1)")]}, "source_url"),
        ({"engine_parts": [part("--- ")]}, "part_number"),
        ({"engine_parts": [part(part_kind="turbo")]}, "part_kind"),
        ({"vehicle_engines": [link(engine_key="nope")]}, "нет двигателя nope"),
        ({"vehicle_engines": [link(vehicle_key="nope")]}, "нет модели nope"),
        ({"engines": [engine(), engine()]}, "engines: повтор bmw-n47"),
        # Один номер, записанный по-разному, это повтор.
        ({"engine_parts": [part("0445110382"), part("0 445-110 382")]}, "engine_parts: повтор"),
        ({"part_numbers": [cross(), cross(oe_number="13537810702")]}, "part_numbers: повтор"),
        ({"engines": [{"engine_key": "x"}]}, "колонки не те"),
    ],
)
def test_bad_rows_are_reported_with_place(bad: dict[str, Any], expected: str) -> None:
    assert expected in problems(archive(tables(**bad)))


def test_all_errors_are_reported_at_once() -> None:
    text = problems(
        archive(tables(engines=[engine(year_from="x")], vehicles=[vehicle(category="boat")]))
    )
    assert "engines.csv:2" in text
    assert "vehicles.csv:2" in text


def test_wrong_files_are_rejected() -> None:
    assert "не архив" in problems(b"hello")
    assert "нет таблиц" in problems(archive())
