"""Русские названия марок и моделей."""

import pytest

from app.modules.vehicles.russian_names import make_search, model_search, query_variants


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("бмв", ["BMW"]),
        ("БМВ n47", ["BMW n47"]),
        ("форсунка на бмв", ["BMW"]),
        ("мерс", ["Mercedes-Benz"]),
        ("Мерседес-Бенц ом651", ["Mercedes-Benz om651"]),
        ("ленд ровер 4.4", ["Land Rover 4.4"]),
        ("фольц", ["VW"]),
        ("volkswagen 2.0", ["VW 2.0"]),  # в справочнике двигателей концерн записан как VW
        ("пежо", ["Peugeot", "PSA"]),
        ("хёндэ", ["Hyundai"]),
        ("камаз", ["КАМАЗ"]),
        ("kamaz", ["КАМАЗ"]),
        ("ом651", ["om651"]),  # русские буквы, похожие на латинские
        ("а2с59513556", ["a2c59513556"]),
    ],
)
def test_query_variants(query: str, expected: list[str]) -> None:
    assert query_variants(query) == expected


@pytest.mark.parametrize("query", ["", "г", "дв", "0 445 110 183", "om651", "распылитель", "%%%"])
def test_ordinary_queries_are_left_alone(query: str) -> None:
    assert query_variants(query) == []


def test_part_of_a_name_is_enough() -> None:
    assert query_variants("мерсед") == ["Mercedes-Benz"]
    assert set(query_variants("мит")) == {"Mitsubishi", "Mitsubishi Fuso"}


def test_list_search_texts() -> None:
    assert {"bmw", "бмв"} <= set(make_search("BMW").split())
    assert "citroen" in make_search("Citroën")
    assert "хендэ" in make_search("Hyundai")  # «ё» и «е» не различаются
    assert make_search("Неизвестная") == "неизвестная"
    assert "спринтер" in model_search("Sprinter 906")
    assert "серия" in model_search("3 Series E90")
    assert "х5" in model_search("X5 F15").split()
    assert "сид" in model_search("Cee'd").split()
    assert {"с", "класс"} <= set(model_search("C-Class W204").split())
