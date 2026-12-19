"""Транзакционная загрузка проверенных физико-химических данных."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, time, timezone
from typing import Any

from sqlalchemy import BigInteger, Column, DateTime, Float, Integer, MetaData, Table, insert, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from core.mapping import MappingTemplate
from core.physchem import TransformResult
from core.validation import ValidationReport


@dataclass(frozen=True)
class LoadResult:
    batch_id: int
    events: int
    measurements: int


def import_hash(file_data: bytes, mapping: MappingTemplate, settings: dict[str, Any]) -> tuple[str, str]:
    file_hash = hashlib.sha256(file_data).hexdigest()
    context = json.dumps({"file_sha256": file_hash, "mapping": json.loads(mapping.to_json()),
                          "settings": settings}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return file_hash, hashlib.sha256(context.encode("utf-8")).hexdigest()


def _one_id(conn, query: str, params: dict[str, Any], label: str) -> int:
    ids = list(conn.execute(text(query), params).scalars())
    if len(ids) != 1:
        raise ValueError(f"{label}: найдено записей {len(ids)}. Уточните сопоставление.")
    return int(ids[0])


def _optional_id(conn, table: str, name: str | None) -> int | None:
    # Имена таблиц берутся исключительно из фиксированного списка.
    queries = {key: f"SELECT id FROM {key} WHERE name = :name" for key in
               ("data_sources", "people", "parameters", "units", "methods")}
    return _one_id(conn, queries[table], {"name": name}, name) if name is not None else None


def load_import(engine: Engine, data: TransformResult, report: ValidationReport, *,
                file_data: bytes, file_name: str, mapping: MappingTemplate,
                settings: dict[str, Any], event_choices: dict[str, int | None],
                warnings_confirmed: bool = False) -> LoadResult:
    """None означает создание события, целое число означает явный выбор существующего ID."""
    if not report.can_import(warnings_confirmed) or data.errors or data.measurements.empty:
        raise ValueError("Загрузка заблокирована результатом проверки.")
    from core.import_schema import check_import_schema

    schema_errors = check_import_schema(engine)
    if schema_errors:
        raise ValueError("Несовместимая схема: " + "; ".join(schema_errors))
    refs = set(data.events["event_ref"])
    if set(event_choices) != refs:
        raise ValueError("Для каждого события явно выберите создание или существующее событие.")
    context = {**settings, "event_choices": event_choices}
    hash_context = {key: value for key, value in context.items() if key != "confirm_similar_measurements"}
    file_hash, digest = import_hash(file_data, mapping, hash_context)
    # Отдельная транзакция сохраняет попытку даже при откате основных данных.
    batch_params = {"name": file_name, "file_hash": file_hash, "digest": digest,
                    "settings": json.dumps(context, ensure_ascii=False)}
    try:
        with engine.begin() as conn:
            batch_id = int(conn.execute(text("""
                INSERT INTO import_batches(file_name,file_sha256,import_sha256,settings,status)
                VALUES (:name,:file_hash,:digest,CAST(:settings AS jsonb),'running') RETURNING id
            """), batch_params).scalar_one())
    except IntegrityError as exc:
        if getattr(getattr(exc, "orig", None), "pgcode", None) != "23505":
            raise
        with engine.begin() as conn:
            rejected_id = conn.execute(text("""INSERT INTO import_batches
                (file_name,file_sha256,import_sha256,settings,status,finished_at,error_message)
                VALUES (:name,:file_hash,:digest,CAST(:settings AS jsonb),'failed',now(),'Повтор импорта')
                RETURNING id"""), batch_params).scalar_one()
            conn.execute(text("""INSERT INTO import_errors(batch_id,severity,code,description)
                VALUES (:id,'ERROR','DUPLICATE_IMPORT','Файл с такими настройками уже загружен или загружается.')"""), {"id": rejected_id})
        raise ValueError("Файл с такими настройками уже загружен или загружается.") from exc
    try:
        with engine.begin() as conn:
            mapping_name = hashlib.sha256(mapping.to_json().encode()).hexdigest()
            conn.execute(text("""
                INSERT INTO import_mappings(name,rules) VALUES (:name,CAST(:rules AS jsonb))
                ON CONFLICT(name) DO NOTHING
            """), {"name": mapping_name, "rules": mapping.to_json()})
            mapping_id = conn.execute(text("SELECT id FROM import_mappings WHERE name=:name"),
                                      {"name": mapping_name}).scalar_one()
            if report.issues:
                conn.execute(text("""INSERT INTO import_errors(batch_id,severity,code,source_row,source_column,description)
                    VALUES (:batch,:severity,:code,:row,:col,:description)"""),
                    [{"batch": batch_id, "severity": i.severity, "code": i.code, "row": i.row,
                      "col": i.column, "description": i.description} for i in report.issues])
            event_ids = {}
            event_data = {e.event_ref: e for e in data.events.itertuples(index=False)}
            # Одинаковый порядок блокировок исключает взаимную блокировку импортов.
            lock_keys = sorted({f"{e.river}|{e.station}|{e.event_date}" for e in event_data.values()})
            for lock_key in lock_keys:
                conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": lock_key})
            created = 0
            for event in data.events.itertuples(index=False):
                if not event.river:
                    raise ValueError(f"{event.event_ref}: укажите реку для однозначного поиска станции.")
                station_id = _one_id(conn, """SELECT s.id FROM stations s JOIN river r ON r.id=s.river_id
                    WHERE s.name=:station AND r.name=:river""", {"station": event.station, "river": event.river}, "Станция")
                source_id = _optional_id(conn, "data_sources", event.source)
                person_id = _optional_id(conn, "people", event.person)
                chosen = event_choices[event.event_ref]
                params = {"station": station_id, "date": event.event_date, "source": source_id,
                          "person": person_id, "conditions": event.conditions}
                if chosen is None:
                    event_id = conn.execute(text("""INSERT INTO sampling_events
                        (station_id,event_date,source_id,person_id,conditions)
                        VALUES (:station,:date,:source,:person,:conditions) RETURNING id"""), params).scalar_one()
                    created += 1
                else:
                    row = conn.execute(text("""SELECT id,station_id,event_date,source_id,person_id,conditions
                        FROM sampling_events WHERE id=:id FOR UPDATE"""), {"id": int(chosen)}).mappings().one_or_none()
                    if row is None or (row["station_id"], row["event_date"], row["source_id"], row["person_id"], row["conditions"]) != (
                        station_id, event.event_date, source_id, person_id, event.conditions):
                        raise ValueError(f"{event.event_ref}: выбранное событие не соответствует атрибутам.")
                    event_id = row["id"]
                event_ids[event.event_ref] = int(event_id)
            # Блокировка выбранных событий сериализует параллельные импорты в них.
            # Проверяем повторы по событию и показателю, единице и методу, включая повторы внутри файла.
            pending = []
            keys = set()
            for m in data.measurements.itertuples(index=False):
                parameter = _optional_id(conn, "parameters", m.parameter)
                unit = _optional_id(conn, "units", m.unit)
                method = _optional_id(conn, "methods", m.method)
                key = (event_ids[m.event_ref], parameter, unit, method)
                if key in keys:
                    raise ValueError(f"Строка {m.source_row}: повтор показателя в событии. Уточните код пробы.")
                keys.add(key)
                exists = conn.execute(text("""SELECT 1 FROM measurements WHERE event_id=:event
                    AND parameter_id=:parameter AND unit_id IS NOT DISTINCT FROM CAST(:unit AS integer)
                    AND method_id IS NOT DISTINCT FROM CAST(:method AS integer) LIMIT 1"""),
                    dict(zip(("event", "parameter", "unit", "method"), key))).first()
                if exists:
                    raise ValueError(f"Строка {m.source_row}: измерение уже есть в выбранном событии.")
                event = event_data[m.event_ref]
                similar = conn.execute(text("""SELECT 1 FROM measurements m
                    JOIN sampling_events e ON e.id=m.event_id
                    WHERE e.station_id=:station AND e.event_date=:date AND m.event_id<>:event
                    AND m.parameter_id=:parameter AND m.value=:value
                    AND m.unit_id IS NOT DISTINCT FROM CAST(:unit AS integer) LIMIT 1"""),
                    {"station": conn.execute(text("""SELECT s.id FROM stations s JOIN river r ON r.id=s.river_id
                        WHERE s.name=:station AND r.name=:river"""), {"station": event.station, "river": event.river}).scalar_one(),
                     "date": event.event_date, "event": key[0], "parameter": parameter, "value": float(m.value), "unit": unit}).first()
                if similar and not settings.get("confirm_similar_measurements", False):
                    raise ValueError(f"Строка {m.source_row}: найдено похожее измерение в другом событии. "
                                     "Подтвердите различие проб перед загрузкой.")
                pending.append({"event_id": key[0], "parameter_id": parameter, "unit_id": unit,
                                "method_id": method, "value": float(m.value), "source_row": int(m.source_row),
                                "source_column": m.source_column})
            # RETURNING с упорядочиванием связывает пакет с исходными ячейками.
            table = Table("measurements", MetaData(), Column("id", BigInteger, primary_key=True),
                          Column("event_id", Integer), Column("parameter_id", Integer),
                          Column("unit_id", Integer), Column("method_id", Integer),
                          Column("value", Float), Column("measured_at", DateTime(timezone=True)))
            dates = {event_ids[e.event_ref]: e.event_date for e in data.events.itertuples(index=False)}
            payload = [{k: v for k, v in m.items() if k not in ("source_row", "source_column")} |
                       {"measured_at": datetime.combine(dates[m["event_id"]], time.min, tzinfo=timezone.utc)}
                       for m in pending]
            returned = conn.execute(insert(table).returning(table.c.id, table.c.measured_at,
                                     sort_by_parameter_order=True), payload).all()
            links = [{"batch": batch_id, "id": r.id, "time": r.measured_at,
                      "row": m["source_row"], "col": m["source_column"]} for r, m in zip(returned, pending)]
            conn.execute(text("""INSERT INTO import_measurements
                (batch_id,measurement_id,measured_at,source_row,source_column)
                VALUES (:batch,:id,:time,:row,:col)"""), links)
            conn.execute(text("""UPDATE import_batches SET status='success',finished_at=now(),mapping_id=:mapping,
                event_count=:events,measurement_count=:count WHERE id=:id"""),
                {"mapping": mapping_id, "events": created, "count": len(pending), "id": batch_id})
        return LoadResult(batch_id, created, len(pending))
    except Exception as exc:
        with engine.begin() as conn:
            conn.execute(text("""UPDATE import_batches SET status='failed',finished_at=now(),error_message=:error
                WHERE id=:id"""), {"error": str(exc)[:1000], "id": batch_id})
            conn.execute(text("""INSERT INTO import_errors(batch_id,severity,code,description)
                VALUES (:id,'ERROR','LOAD_FAILED',:error)"""), {"id": batch_id, "error": str(exc)[:1000]})
        raise
