"""Проверка необходимой структуры PostgreSQL перед загрузкой."""

from sqlalchemy import inspect
from sqlalchemy.engine import Engine

REQUIRED = {
    "river": {"id", "name"}, "stations": {"id", "river_id", "name"},
    "people": {"id", "name"}, "data_sources": {"id", "name"},
    "parameters": {"id", "name"}, "units": {"id", "name"}, "methods": {"id", "name"},
    "sampling_events": {"id", "station_id", "event_date", "source_id", "person_id", "conditions"},
    "measurements": {"id", "event_id", "parameter_id", "value", "unit_id", "method_id", "measured_at", "qa_flag"},
    "import_batches": {"id", "file_name", "file_sha256", "import_sha256", "settings", "mapping_id", "status", "finished_at", "event_count", "measurement_count", "error_message"},
    "import_mappings": {"id", "name", "rules"},
    "import_errors": {"batch_id", "severity", "code", "source_row", "source_column", "description"},
    "import_measurements": {"batch_id", "measurement_id", "measured_at", "source_row", "source_column"},
}
FOREIGN_KEYS = {
    "stations": {("river_id", "river", "id")},
    "sampling_events": {("station_id", "stations", "id"), ("source_id", "data_sources", "id"), ("person_id", "people", "id")},
    "measurements": {("event_id", "sampling_events", "id"), ("parameter_id", "parameters", "id"), ("unit_id", "units", "id"), ("method_id", "methods", "id")},
    "import_batches": {("mapping_id", "import_mappings", "id")},
    "import_errors": {("batch_id", "import_batches", "id")},
}


def check_import_schema(engine: Engine) -> list[str]:
    """Проверить таблицы, столбцы, обязательность и внешние ключи без изменений."""
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    errors = []
    for table, columns in REQUIRED.items():
        if table not in tables:
            errors.append(f"Отсутствует таблица {table}.")
            continue
        actual = {c["name"]: c for c in inspector.get_columns(table)}
        if columns - actual.keys():
            errors.append(f"{table}: отсутствуют столбцы {', '.join(sorted(columns - actual.keys()))}.")
        for column in {"station_id", "event_date"} if table == "sampling_events" else ({"event_id", "parameter_id", "value", "measured_at"} if table == "measurements" else set()):
            if column in actual and actual[column]["nullable"]:
                errors.append(f"{table}.{column}: ожидается NOT NULL.")
        if table == "measurements":
            pk = set(inspector.get_pk_constraint(table).get("constrained_columns") or [])
            if pk != {"id", "measured_at"}:
                errors.append("measurements: ожидается составной ключ (id, measured_at).")
        if table == "import_batches":
            indexes = inspector.get_indexes(table)
            if not any(i.get("unique") and i.get("column_names") == ["import_sha256"] for i in indexes):
                errors.append("import_batches: отсутствует уникальный индекс import_sha256.")
        expected = FOREIGN_KEYS.get(table, set())
        if expected:
            found = {(fk["constrained_columns"][0], fk["referred_table"], fk["referred_columns"][0])
                     for fk in inspector.get_foreign_keys(table) if len(fk["constrained_columns"]) == 1}
            if expected - found:
                errors.append(f"{table}: отсутствуют внешние ключи {sorted(expected - found)}.")
    return errors
