"""Проверка CSV без базы данных."""

from __future__ import annotations

from pathlib import Path

from core.csv_import import read_csv, validate
from core.registry import TABLE_LIST, TABLES

SAMPLE_ORDER = (
    "river",
    "people",
    "data_sources",
    "stations",
    "sampling_events",
    "measurements",
    "taxa_occurrences",
    "sediment_samples",
)


def test_valid_csv_passes() -> None:
    frame = read_csv("name\nРуководитель\n".encode())
    errors = validate(TABLES["role"], frame)
    assert errors == []
    assert frame.iloc[0]["name"] == "Руководитель"


def test_missing_required_column() -> None:
    frame = read_csv(b"parameter_id,value\n1,1.5\n")
    errors = validate(TABLES["measurements"], frame)
    assert any("event_id" in message for message in errors)


def test_unknown_column() -> None:
    frame = read_csv(b"event_id,parameter_id,value,comment\n1,1,1.5,x\n")
    errors = validate(TABLES["measurements"], frame)
    assert any("comment" in message and "Допустимые" in message for message in errors)


def test_empty_required_value() -> None:
    frame = read_csv(b"id,name\n1,\n")
    errors = validate(TABLES["role"], frame)
    assert any("Строка 2" in message and "name" in message for message in errors)


def test_invalid_qa_flag() -> None:
    frame = read_csv(b"event_id,parameter_id,value,qa_flag\n1,1,1.5,approved\n")
    errors = validate(TABLES["measurements"], frame)
    assert any("qa_flag" in message for message in errors)


def test_lon_out_of_range() -> None:
    frame = read_csv("river_id,name,lon,lat\n1,Станция,181,55.01\n".encode())
    errors = validate(TABLES["stations"], frame)
    assert any("lon" in message and "181" in message for message in errors)


def test_decimal_comma() -> None:
    frame = read_csv('event_id,parameter_id,value\n1,3,"12,5"\n'.encode())
    errors = validate(TABLES["measurements"], frame)
    assert errors == []
    assert frame.iloc[0]["value"] == 12.5


def test_semicolon_delimiter() -> None:
    frame = read_csv("name;contact\nИванов;a@b.c\n".encode())
    assert list(frame.columns) == ["name", "contact"]
    errors = validate(TABLES["people"], frame)
    assert errors == []
    assert frame.iloc[0]["name"] == "Иванов"


def test_fk_label_parsed_back_to_id() -> None:
    from core.crud import _python

    assert _python("station_id", "3: 2024-06-12 / Обь") == 3
    assert _python("role_id", "2 — Сотрудник") == 2
    assert _python("role_id", "2") == 2


def test_file_like_is_reread_from_start() -> None:
    class FakeUpload:
        def __init__(self, data: bytes) -> None:
            self.data = data
            self.pos = 0

        def seek(self, pos: int) -> None:
            self.pos = pos

        def read(self) -> bytes:
            if self.pos >= len(self.data):
                return b""
            chunk = self.data[self.pos :]
            self.pos = len(self.data)
            return chunk

    payload = FakeUpload("name\nОбь\n".encode())
    first = read_csv(payload)
    second = read_csv(payload)
    assert first.iloc[0]["name"] == second.iloc[0]["name"] == "Обь"


def test_registry_lists_all_tables() -> None:
    assert len(TABLE_LIST) == 13
    assert set(TABLES) == {
        "role",
        "people",
        "data_sources",
        "river",
        "stations",
        "units",
        "methods",
        "parameters",
        "taxa",
        "sampling_events",
        "measurements",
        "taxa_occurrences",
        "sediment_samples",
    }


def test_sample_files_match_registry() -> None:
    root = Path(__file__).resolve().parents[1] / "sample_data"
    for name in SAMPLE_ORDER:
        frame = read_csv(root / f"{name}.csv")
        errors = validate(TABLES[name], frame)
        assert errors == [], errors
        assert 3 <= len(frame) <= 5
