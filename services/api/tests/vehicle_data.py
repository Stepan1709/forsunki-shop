"""Маленький архив базы знаний по технике для тестов: та же форма, что у настоящего."""

import csv
import io
import zipfile
from typing import Any

SRC = "https://example.com/page"

Tables = dict[str, list[dict[str, Any]]]


def engine(key: str = "bmw-n47", **extra: Any) -> dict[str, Any]:
    return {
        "engine_key": key,
        "brand": "BMW",
        "code": key.upper(),
        "variant": "",
        "display_name": f"BMW {key} 2.0d",
        "displacement_l": "2.0",
        "power_hp": "143|177",
        "fuel_system": "common_rail",
        "system_maker": "Bosch",
        "year_from": "2007",
        "year_to": "",
        "aliases": "",
        "source_url": SRC,
        **extra,
    }


def vehicle(key: str = "bmw-3-e90", **extra: Any) -> dict[str, Any]:
    return {
        "vehicle_key": key,
        "make": "BMW",
        "model": "3 Series",
        "generation": "E90",
        "body_code": "",
        "year_from": "2005",
        "year_to": "2012",
        "category": "passenger",
        "source_url": SRC,
        **extra,
    }


def link(**extra: Any) -> dict[str, Any]:
    return {
        "vehicle_key": "bmw-3-e90",
        "engine_key": "bmw-n47",
        "trade_name": "320d",
        "power_hp": "177",
        "year_from": "2007",
        "year_to": "2012",
        "confidence": "high",
        "source_url": SRC,
        "note": "",
        **extra,
    }


def part(number: str = "0 445 110 382", **extra: Any) -> dict[str, Any]:
    return {
        "engine_key": "bmw-n47",
        "part_kind": "injector",
        "manufacturer": "Bosch",
        "part_number": number,
        "actuator": "electromagnetic",
        "fits_note": "до 05.2010, 177 л.с.",
        "is_original": "true",
        "replaced_by": "",
        "parent_part_number": "",
        "confidence": "medium",
        "source_url": SRC,
        "source_url_2": "",
        "note": "",
        **extra,
    }


def cross(**extra: Any) -> dict[str, Any]:
    return {
        "manufacturer": "Bosch",
        "part_number": "0445110382",
        "oe_brand": "BMW",
        "oe_number": "13 53 7 810 702",
        "confidence": "high",
        "source_url": SRC,
        **extra,
    }


def tables(**replace: list[dict[str, Any]]) -> Tables:
    base: Tables = {
        "engines": [engine()],
        "vehicles": [vehicle()],
        "vehicle_engines": [link()],
        "engine_parts": [part()],
        "part_numbers": [cross()],
    }
    return {**base, **replace}


def archive(*portions: Tables, prefix: str = "forsunki-data/") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr(f"{prefix}README.md", "описание")
        for number, portion in enumerate(portions):
            z.writestr(f"{prefix}portion-{number}/gaps.csv", "engine_key,comment\n")
            for name, rows in portion.items():
                text = io.StringIO(newline="")
                writer = csv.DictWriter(text, fieldnames=list(rows[0]) if rows else ["x"])
                writer.writeheader()
                writer.writerows(rows)
                z.writestr(f"{prefix}portion-{number}/{name}.csv", text.getvalue())
    return buffer.getvalue()
