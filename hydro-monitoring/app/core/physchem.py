"""Преобразование физико-химических данных в промежуточную модель без записи в БД."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from core.mapping import MappingTemplate
from core.transform import Issue, clean_text, parse_date, parse_number

EVENT_FIELDS = ("river", "station", "event_date", "source", "person", "conditions", "event_key")
MEASUREMENT_COLUMNS = ("event_ref", "parameter", "value", "unit", "method", "source_row", "source_column")


@dataclass
class TransformResult:
    events: pd.DataFrame = field(default_factory=pd.DataFrame)
    measurements: pd.DataFrame = field(default_factory=pd.DataFrame)
    issues: list[Issue] = field(default_factory=list)

    @property
    def errors(self) -> list[Issue]:
        return [issue for issue in self.issues if issue.severity == "error"]


def transform_physchem(frame: pd.DataFrame, mapping: MappingTemplate,
                       source_rows: list[int] | None = None) -> TransformResult:
    """Создать события и измерения. Привязка к справочникам только по явным правилам."""
    result = TransformResult()
    errors = mapping.validate(list(frame.columns))
    if errors:
        result.issues.extend(Issue("error", error) for error in errors)
        return result
    if source_rows is None:
        source_rows = list(range(2, len(frame) + 2))
    if len(source_rows) != len(frame):
        raise ValueError("Число исходных строк не совпадает с DataFrame.")
    events: dict[tuple[Any, ...], dict[str, Any]] = {}
    measurements = []

    def resolve(field: str, value: Any) -> str | None:
        text = clean_text(value)
        return mapping.resolutions.get(field, {}).get(text, text) if text is not None else None

    for position, (_, row) in enumerate(frame.iterrows()):
        source_row = source_rows[position]

        def raw(field: str) -> Any:
            column = mapping.fields.get(field)
            value = row[column] if column else None
            return value if clean_text(value) is not None else mapping.defaults.get(field)

        event = {key: resolve(key, raw(key)) for key in EVENT_FIELDS if key != "event_date"}
        try:
            event["event_date"] = parse_date(raw("event_date"))
        except ValueError as exc:
            result.issues.append(Issue("error", str(exc), source_row, mapping.fields.get("event_date")))
            continue
        if not event["station"] or not event["event_date"]:
            result.issues.append(Issue("error", "Не указаны станция или дата.", source_row))
            continue
        # Код пробы позволяет различать события одной станции в один день.
        key = (event["river"], event["station"], event["event_date"], event["source"], event["event_key"])
        if key not in events:
            events[key] = {"event_ref": f"E{len(events) + 1}", **event, "source_row": source_row}
        elif any(events[key][field] != event[field] for field in EVENT_FIELDS):
            result.issues.append(Issue("error", "Противоречивые атрибуты одного события.", source_row))
            continue
        elif mapping.layout == "wide" and not event["event_key"]:
            result.issues.append(Issue("warning", "Повтор станции и даты объединён в событие. Для разных проб укажите код события.", source_row))
        event_ref = events[key]["event_ref"]
        if mapping.layout == "wide":
            cells = [(column, name, row[column]) for column, name in mapping.measures.items()]
        else:
            cells = [(mapping.fields["value"], raw("parameter"), raw("value"))]
        for column, parameter, value in cells:
            parameter = resolve("parameter", parameter)
            if clean_text(value) is None:
                result.issues.append(Issue("warning", "Пустое измерение пропущено.", source_row, column))
                continue
            if not parameter:
                result.issues.append(Issue("error", "Не указан показатель.", source_row, column))
                continue
            try:
                number = parse_number(value)
            except ValueError as exc:
                result.issues.append(Issue("error", str(exc), source_row, column))
                continue
            measurements.append({"event_ref": event_ref, "parameter": parameter, "value": number,
                                 "unit": resolve("unit", raw("unit")), "method": resolve("method", raw("method")),
                                 "source_row": source_row, "source_column": column})
    result.events = pd.DataFrame(events.values(), columns=("event_ref", *EVENT_FIELDS, "source_row"))
    result.measurements = pd.DataFrame(measurements, columns=MEASUREMENT_COLUMNS)
    return result
