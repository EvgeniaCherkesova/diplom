"""Проверка промежуточных физико-химических данных без записи в БД."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

import pandas as pd
import pandera as pa

from core.physchem import TransformResult

Severity = Literal["ERROR", "WARNING"]


@dataclass(frozen=True)
class ValidationIssue:
    severity: Severity
    code: str
    row: int | None
    column: str | None
    value: Any
    description: str
    suggestion: str


@dataclass
class ValidationReport:
    issues: list[ValidationIssue] = field(default_factory=list)
    record_count: int = 0
    valid_records: int = 0

    @property
    def errors(self) -> int:
        return sum(i.severity == "ERROR" for i in self.issues)

    @property
    def warnings(self) -> int:
        return sum(i.severity == "WARNING" for i in self.issues)

    def can_import(self, warnings_confirmed: bool = False) -> bool:
        return self.errors == 0 and (self.warnings == 0 or warnings_confirmed)

    def report_frame(self) -> pd.DataFrame:
        return pd.DataFrame([asdict(issue) for issue in self.issues], columns=ValidationIssue.__dataclass_fields__)

    def csv_bytes(self) -> bytes:
        return self.report_frame().to_csv(index=False).encode("utf-8-sig")


@dataclass
class ReferenceSnapshot:
    catalogs: dict[str, list[str]] = field(default_factory=dict)
    stations: list[tuple[str, str | None]] = field(default_factory=list)
    # Существующие измерения по дате, станции, реке, источнику, показателю и значению.
    measurements: set[tuple[Any, ...]] = field(default_factory=set)


_EVENT_COLUMNS = ("event_ref", "station", "event_date", "source_row", "river", "source", "person")
_MEASURE_COLUMNS = ("event_ref", "parameter", "value", "unit", "method", "source_row", "source_column")
_EVENT_SCHEMA = pa.DataFrameSchema({"event_ref": pa.Column(str), "station": pa.Column(str),
                                    "event_date": pa.Column(object), "source_row": pa.Column(int, coerce=True)})
_MEASURE_SCHEMA = pa.DataFrameSchema({"event_ref": pa.Column(str), "parameter": pa.Column(str),
                                      "value": pa.Column(object), "source_row": pa.Column(int, coerce=True),
                                      "source_column": pa.Column(str)})


def validate_physchem(data: TransformResult, *, references: ReferenceSnapshot | None = None,
                      original: pd.DataFrame | None = None,
                      source_rows: list[int] | None = None,
                      field_mapping: dict[str, str] | None = None) -> ValidationReport:
    """Проверить структуру, типы, смысл, ссылки и повторы. Входные данные не изменяются."""
    report = ValidationReport(record_count=len(data.measurements))
    original_rows = dict(zip(source_rows or [], range(len(original)))) if original is not None else {}
    bad_rows: set[int] = set()
    bad_cells: set[tuple[int, str]] = set()
    bad_events: set[str] = set()

    def add(severity: Severity, code: str, row: int | None, column: str | None,
            value: Any, description: str, suggestion: str) -> None:
        column = (field_mapping or {}).get(column, column)
        if original is not None and row in original_rows and column in original.columns:
            value = original.iloc[original_rows[row]][column]
        report.issues.append(ValidationIssue(severity, code, row, column, value, description, suggestion))
        if severity == "ERROR" and row is not None:
            if column is None:
                bad_rows.add(row)
            else:
                bad_cells.add((row, column))

    for issue in data.issues:
        add("ERROR" if issue.severity == "error" else "WARNING", "TRANSFORM", issue.row, issue.column,
            None, issue.message, "Проверьте исходную строку и сопоставление полей.")
    for frame, required, schema in ((data.events, _EVENT_COLUMNS, _EVENT_SCHEMA),
                                    (data.measurements, _MEASURE_COLUMNS, _MEASURE_SCHEMA)):
        missing = set(required) - set(frame.columns)
        if missing:
            add("ERROR", "STRUCTURE", None, None, None, "Отсутствуют поля: " + ", ".join(sorted(missing)),
                "Проверьте структуру промежуточной модели.")
            return report
        try:
            schema.validate(frame, lazy=True)
        except pa.errors.SchemaErrors as exc:
            add("ERROR", "TYPE_SCHEMA", None, None, None, str(exc.failure_cases.to_string(index=False)),
                "Проверьте типы полей промежуточной модели.")
        except pa.errors.SchemaError as exc:
            add("ERROR", "TYPE_SCHEMA", None, None, None, str(exc), "Проверьте типы полей.")

    events = {row.event_ref: row for row in data.events.itertuples(index=False)}
    if len(events) != len(data.events):
        add("ERROR", "DUPLICATE_EVENT_REF", None, None, None, "Повторяется ссылка на событие.", "Проверьте идентификаторы событий.")
    if not len(data.measurements):
        add("ERROR", "NO_MEASUREMENTS", None, None, None, "Нет измерений для импорта.", "Проверьте исходные данные и сопоставление.")
    db_keys = set()
    if references:
        for *prefix, value in references.measurements:
            db_keys.add((*prefix, Decimal(str(value))))
    for event in events.values():
        before = report.errors
        row = event.source_row
        if not isinstance(event.event_date, date) or isinstance(event.event_date, datetime):
            add("ERROR", "DATE_TYPE", row, "event_date", event.event_date, "Некорректный тип даты события.", "Укажите дату отбора.")
        if not event.station:
            add("ERROR", "STATION_REQUIRED", row, "station", event.station, "Не указана станция.", "Укажите станцию.")
        if references:
            for field_name in ("river", "source", "person"):
                value = getattr(event, field_name, None)
                if value and value not in references.catalogs.get(field_name, []):
                    add("ERROR", "REFERENCE_UNKNOWN", row, field_name, value, f"Не найдено в справочнике: {field_name}.",
                        "Сопоставьте с существующей записью или подтвердите создание на этапе загрузки.")
            matches = [river for station, river in references.stations if station == event.station
                       and (not event.river or river == event.river)]
            if len(matches) != 1:
                add("ERROR", "STATION_REFERENCE", row, "station", event.station,
                    "Станция отсутствует или неоднозначна для указанной реки.", "Укажите реку и сопоставьте станцию.")
        if report.errors > before:
            bad_events.add(event.event_ref)

    seen: set[tuple[Any, ...]] = set()
    possible_duplicates: set[tuple[Any, ...]] = set()
    units_by_parameter: dict[str, set[str]] = {}
    valid = 0
    for measurement in data.measurements.itertuples(index=False):
        row, col = measurement.source_row, measurement.source_column
        event = events.get(measurement.event_ref)
        if event is None:
            add("ERROR", "EVENT_REFERENCE", row, col, measurement.event_ref, "Событие не найдено.", "Проверьте связь с событием.")
        if not isinstance(measurement.value, (int, float, Decimal)) or isinstance(measurement.value, bool) or not Decimal(str(measurement.value)).is_finite():
            add("ERROR", "VALUE_TYPE", row, col, measurement.value, "Значение должно быть конечным числом.", "Проверьте числовое значение.")
        if not measurement.parameter:
            add("ERROR", "PARAMETER_REQUIRED", row, col, measurement.parameter, "Не указан показатель.", "Укажите показатель.")
        if references:
            for field_name in ("parameter", "unit", "method"):
                value = getattr(measurement, field_name, None)
                if value and value not in references.catalogs.get(field_name, []):
                    source_column = (field_mapping or {}).get(field_name)
                    if field_name == "parameter" and source_column is None:
                        source_column = col
                    add("ERROR", "REFERENCE_UNKNOWN", row, source_column, value, f"Не найдено в справочнике: {field_name}.",
                        "Проверьте соответствие справочнику. Единицы не пересчитываются автоматически.")
        if measurement.unit:
            units_by_parameter.setdefault(measurement.parameter, set()).add(measurement.unit)
        key = (measurement.event_ref, measurement.parameter, measurement.unit, measurement.method, measurement.value)
        if key in seen:
            add("WARNING", "DUPLICATE_FILE", row, col, measurement.value, "Повтор измерения в файле.", "Проверьте, является ли это повторной пробой.")
        if event:
            candidate = (event.event_date, event.station, event.river, event.source,
                         measurement.parameter, measurement.unit, measurement.method, measurement.value)
            if candidate in possible_duplicates and key not in seen:
                add("WARNING", "POSSIBLE_DUPLICATE", row, col, measurement.value,
                    "Похожие измерения в разных событиях.", "Проверьте коды проб.")
            possible_duplicates.add(candidate)
        seen.add(key)
        if references and event:
            db_key = (event.event_date, event.station, event.river, event.source, measurement.parameter, measurement.value)
            if db_key in db_keys:
                add("WARNING", "DUPLICATE_DB", row, col, measurement.value, "В базе есть похожее измерение.", "Проверьте существующую запись перед импортом.")
        if measurement.event_ref not in bad_events and row not in bad_rows and (row, col) not in bad_cells:
            valid += 1
    report.valid_records = valid
    for parameter, units in units_by_parameter.items():
        if len(units) > 1:
            add("WARNING", "MIXED_UNITS", None, None, parameter,
                f"Для показателя {parameter} указаны разные единицы измерения.",
                "Проверьте единицы. Автоматический пересчёт не выполняется.")
    return report
