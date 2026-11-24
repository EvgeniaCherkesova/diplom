"""Чтение и запись таблиц. Имена таблиц и столбцов — только из реестра."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from numbers import Integral
from typing import Any

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from core.db import get_engine
from core.registry import (
    FOREIGN_KEYS,
    NAME_CONFLICT_TABLES,
    TABLES,
    TableSpec,
    column_type,
    geom_mode,
    require_spec,
)

_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")


@dataclass
class ChangeStats:
    updated: int = 0
    inserted: int = 0
    deleted: int = 0
    error: str | None = None


def fetch_table(
    spec: TableSpec,
    limit: int = 500,
    offset: int = 0,
    search: str | None = None,
) -> pd.DataFrame:
    """Страница строк. Поиск — ILIKE по текстовым столбцам, значения только параметрами."""
    _known(spec)
    where, params = _search_clause(spec, search)
    params["limit"] = max(1, min(int(limit), 5000))
    params["offset"] = max(0, int(offset))
    selected = ", ".join(
        f"{_expr(spec, column)} AS {_q(column)}" for column in spec.columns
    )
    sql = (
        f"SELECT {selected} FROM {_q(spec.name)}{where} "
        f"ORDER BY {_q(spec.pk)} LIMIT :limit OFFSET :offset"
    )
    frame = pd.read_sql(text(sql), get_engine(), params=params)
    return _normalize_frame(spec, frame)


def count_rows(spec: TableSpec, search: str | None = None) -> int:
    _known(spec)
    where, params = _search_clause(spec, search)
    sql = f"SELECT COUNT(*) AS n FROM {_q(spec.name)}{where}"
    with get_engine().connect() as conn:
        value = conn.execute(text(sql), params).scalar()
    return int(value or 0)


def fetch_fk_options(table: str) -> dict[int, str]:
    """Подписи внешних ключей: name, для событий отбора — «дата / станция»."""
    spec = require_spec(table)
    if spec.name == "sampling_events":
        sql = """
            SELECT e.id,
                   to_char(e.event_date, 'YYYY-MM-DD')
                   || ' / '
                   || COALESCE(s.name, 'без названия') AS label
            FROM sampling_events AS e
            LEFT JOIN stations AS s ON s.id = e.station_id
            ORDER BY e.id
        """
    else:
        sql = (
            f"SELECT {_q('id')}, COALESCE({_q('name')}, {_q('id')}::text) AS label "
            f"FROM {_q(spec.name)} ORDER BY {_q('id')}"
        )
    with get_engine().connect() as conn:
        rows = conn.execute(text(sql))
        return {int(row.id): str(row.label) for row in rows}


def apply_changes(
    spec: TableSpec,
    original_df: pd.DataFrame,
    edited_df: pd.DataFrame,
) -> ChangeStats:
    """Вставка, правка и удаление одной транзакцией. Ошибка откатывает всё."""
    try:
        _known(spec)
        original = _index_by_pk(spec, original_df, allow_new=False)
        edited, new_rows = _index_by_pk(spec, edited_df, allow_new=True)
    except (TypeError, ValueError) as exc:
        return ChangeStats(error=f"Некорректные данные: {exc}")

    deleted = [pk for pk in original if pk not in edited]
    updated: list[Any] = []
    for pk, row in edited.items():
        if pk not in original:
            return ChangeStats(
                error=(
                    f"Строка с id={pk} отсутствует на текущей странице "
                    "и не может быть изменена."
                )
            )
        if _row_changed(spec, original[pk], row):
            updated.append(row)
    inserted = [row for row in new_rows if not _is_blank(spec, row)]
    if not deleted and not updated and not inserted:
        return ChangeStats()

    try:
        with get_engine().begin() as conn:
            for pk in deleted:
                predicate, key_params = _row_key(spec, original[pk])
                conn.execute(
                    text(
                        f"DELETE FROM {_q(spec.name)} WHERE {predicate}"
                    ),
                    key_params,
                )
            for row in updated:
                _update_row(conn, spec, row)
            inserted_count = (
                insert_dataframe(conn, spec, pd.DataFrame(inserted))
                if inserted
                else 0
            )
        return ChangeStats(
            updated=len(updated),
            inserted=inserted_count,
            deleted=len(deleted),
        )
    except (SQLAlchemyError, ValueError, TypeError) as exc:
        if isinstance(exc, SQLAlchemyError):
            return ChangeStats(error=humanize_db_error(exc))
        return ChangeStats(error=str(exc))


def insert_dataframe(conn: Connection, spec: TableSpec, df: pd.DataFrame) -> int:
    """Вставить строки в уже открытой транзакции. Возвращает число реально вставленных."""
    _known(spec)
    if df is None or df.empty:
        return 0
    inserted = 0
    explicit_id = False
    for _, row in df.iterrows():
        if _is_blank(spec, row):
            continue
        used_explicit_id, rowcount = _insert_row(conn, spec, row)
        explicit_id = explicit_id or used_explicit_id
        inserted += rowcount
    if explicit_id:
        _sync_sequence(conn, spec)
    return inserted


def humanize_db_error(exc: Exception) -> str:
    orig = getattr(exc, "orig", None)
    code = getattr(orig, "pgcode", None)
    detail = ""
    diag = getattr(orig, "diag", None)
    if diag is not None:
        detail = getattr(diag, "message_primary", None) or ""
        column = getattr(diag, "column_name", None)
        if column:
            detail = f"{detail} (столбец {column})".strip()
    if not detail:
        detail = str(orig or exc)
    if len(detail) > 400:
        detail = detail[:400] + "…"
    prefixes = {
        "23503": "Нарушение внешнего ключа: связанная запись не найдена или на строку ещё ссылаются другие записи.",
        "23505": "Нарушение уникальности: такая запись уже есть.",
        "23502": "Не заполнено обязательное поле.",
        "23514": "Нарушено ограничение проверки.",
        "22P02": "Некорректный формат значения.",
        "22003": "Число вне допустимого диапазона.",
        "22007": "Некорректная дата или время.",
    }
    lowered = detail.lower()
    if "parse error" in lowered or "wkt" in lowered or "ewkt" in lowered:
        prefix = "Некорректная геометрия WKT."
    else:
        prefix = prefixes.get(code, "Ошибка базы данных.")
    return f"{prefix} {detail}".strip()


def _known(spec: TableSpec) -> None:
    registered = TABLES.get(spec.name)
    if registered is None or list(registered.columns) != list(spec.columns):
        raise ValueError(f"Таблица «{spec.name}» не описана в реестре.")


def _q(name: str) -> str:
    if not _IDENT.fullmatch(name):
        raise ValueError(f"Недопустимое имя столбца или таблицы: {name}")
    return f'"{name}"'


def _expr(spec: TableSpec, column: str) -> str:
    mode = geom_mode(spec)
    if mode == "point" and column == "lon":
        return "ST_X(geom)"
    if mode == "point" and column == "lat":
        return "ST_Y(geom)"
    if mode == "wkt" and column == "wkt":
        return "ST_AsText(geom)"
    return _q(column)


def _search_clause(spec: TableSpec, search: str | None) -> tuple[str, dict[str, Any]]:
    if search is None or not str(search).strip():
        return "", {}
    columns = [
        column
        for column in spec.columns
        if column_type(column) == "text" and column not in FOREIGN_KEYS.get(spec.name, {})
    ]
    if not columns:
        return "", {}
    parts = [f"{_expr(spec, column)} ILIKE :search ESCAPE '\\'" for column in columns]
    escaped = (
        str(search)
        .replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )
    return " WHERE " + " OR ".join(parts), {"search": f"%{escaped}%"}


def _normalize_frame(spec: TableSpec, frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy()
    for column in spec.columns:
        if column not in out.columns:
            out[column] = None
        kind = column_type(column)
        if kind == "int":
            out[column] = pd.to_numeric(out[column], errors="coerce").astype("Int64")
        elif kind == "float":
            out[column] = pd.to_numeric(out[column], errors="coerce").astype("float64")
        elif kind == "date":
            out[column] = pd.to_datetime(
                [_as_date(value) if not _is_empty(value) else pd.NaT for value in out[column]],
                errors="coerce",
            )
        elif kind == "timestamptz":
            out[column] = [_as_datetime(value) if not _is_empty(value) else None for value in out[column]]
        else:
            out[column] = pd.Series(
                [None if _is_empty(value) else str(value) for value in out[column]],
                index=out.index,
                dtype="object",
            )
    return out.loc[:, spec.columns]


def _index_by_pk(
    spec: TableSpec, frame: pd.DataFrame, *, allow_new: bool
) -> dict[int, Any] | tuple[dict[int, Any], list[Any]]:
    indexed: dict[int, Any] = {}
    new_rows: list[Any] = []
    if frame is None or frame.empty:
        return (indexed, new_rows) if allow_new else indexed
    for _, row in frame.iterrows():
        pk = _python(spec.pk, _cell(row, spec.pk))
        if pk is None:
            if not allow_new:
                raise ValueError("В исходных данных есть строка без id.")
            new_rows.append(row)
            continue
        if pk in indexed:
            raise ValueError(f"Повторяется первичный ключ id={pk}.")
        indexed[pk] = row
    if allow_new:
        return indexed, new_rows
    return indexed


def _row_changed(spec: TableSpec, old: Any, new: Any) -> bool:
    for column in spec.columns:
        if column in spec.readonly:
            continue
        if not _same(column, _cell(old, column), _cell(new, column)):
            return True
    return False


def _is_blank(spec: TableSpec, row: Any) -> bool:
    for column in spec.columns:
        if column in spec.readonly or column == "qa_flag":
            continue
        if _python(column, _cell(row, column)) is not None:
            return False
    return True


def _insert_row(conn: Connection, spec: TableSpec, row: Any) -> tuple[bool, int]:
    mode = geom_mode(spec)
    columns: list[str] = []
    values_sql: list[str] = []
    params: dict[str, Any] = {}
    explicit_id = False
    measured_at_from_event = False
    for column in spec.columns:
        if mode == "point" and column in {"lon", "lat"}:
            continue
        if mode == "wkt" and column == "wkt":
            continue
        value = _python(column, _cell(row, column))
        if spec.name == "measurements" and column == "measured_at" and value is None:
            # Не полагаемся только на trigger: он мог отсутствовать в уже созданной БД.
            # Берём дату события прямо в INSERT, поэтому CSV может не содержать measured_at.
            columns.append(column)
            values_sql.append(
                "(SELECT event_date::timestamptz FROM sampling_events WHERE id = :event_id)"
            )
            measured_at_from_event = True
            continue
        if column == spec.pk:
            if value is None:
                continue
            explicit_id = True
        if value is None and column in {"measured_at", "qa_flag"}:
            continue
        if value is None and column not in spec.required and column != spec.pk:
            continue
        columns.append(column)
        values_sql.append(f":{column}")
        params[column] = value
    if mode == "point":
        lon = _python("lon", _cell(row, "lon"))
        lat = _python("lat", _cell(row, "lat"))
        _check_point(lon, lat)
        columns.append(spec.geom or "geom")
        values_sql.append(
            "CASE WHEN :lon IS NULL OR :lat IS NULL THEN NULL "
            "ELSE ST_SetSRID(ST_MakePoint(:lon, :lat), 4326) END"
        )
        params["lon"] = lon
        params["lat"] = lat
    if measured_at_from_event and "event_id" not in params:
        params["event_id"] = _python("event_id", _cell(row, "event_id"))
    elif mode == "wkt":
        columns.append(spec.geom or "geom")
        values_sql.append(
            "CASE WHEN :wkt IS NULL OR btrim(:wkt) = '' THEN NULL "
            "ELSE ST_GeomFromText(:wkt, 4326) END"
        )
        params["wkt"] = _python("wkt", _cell(row, "wkt"))
    if not columns:
        return explicit_id, 0
    conflict = (
        " ON CONFLICT (name) DO NOTHING" if spec.name in NAME_CONFLICT_TABLES else ""
    )
    sql = (
        f"INSERT INTO {_q(spec.name)} ({', '.join(_q(column) for column in columns)}) "
        f"VALUES ({', '.join(values_sql)}){conflict}"
    )
    result = conn.execute(text(sql), params)
    rowcount = result.rowcount
    if rowcount is None or rowcount < 0:
        rowcount = 1
    return explicit_id, int(rowcount)


def _update_row(conn: Connection, spec: TableSpec, row: Any) -> None:
    mode = geom_mode(spec)
    assignments: list[str] = []
    params: dict[str, Any] = {}
    for column in spec.columns:
        if column in spec.readonly:
            continue
        if mode == "point" and column in {"lon", "lat"}:
            continue
        if mode == "wkt" and column == "wkt":
            continue
        value = _python(column, _cell(row, column))
        if column == "qa_flag" and value is None:
            value = "raw"
        assignments.append(f"{_q(column)} = :{column}")
        params[column] = value
    if mode == "point":
        lon = _python("lon", _cell(row, "lon"))
        lat = _python("lat", _cell(row, "lat"))
        _check_point(lon, lat)
        assignments.append(
            f"{_q(spec.geom or 'geom')} = CASE WHEN :lon IS NULL OR :lat IS NULL "
            "THEN NULL ELSE ST_SetSRID(ST_MakePoint(:lon, :lat), 4326) END"
        )
        params["lon"] = lon
        params["lat"] = lat
    if not assignments:
        return
    predicate, key_params = _row_key(spec, row)
    params.update(key_params)
    sql = (
        f"UPDATE {_q(spec.name)} SET {', '.join(assignments)} "
        f"WHERE {predicate}"
    )
    conn.execute(text(sql), params)


def _row_key(spec: TableSpec, row: Any) -> tuple[str, dict[str, Any]]:
    """Build the full primary-key predicate, including the hypertable partition key."""
    params = {"row_pk": _python(spec.pk, _cell(row, spec.pk))}
    predicate = f"{_q(spec.pk)} = :row_pk"
    if spec.name == "measurements":
        measured_at = _python("measured_at", _cell(row, "measured_at"))
        if measured_at is None:
            raise ValueError("Для measurements требуется measured_at для идентификации строки.")
        predicate += ' AND "measured_at" = :row_measured_at'
        params["row_measured_at"] = measured_at
    return predicate, params


def _sync_sequence(conn: Connection, spec: TableSpec) -> None:
    conn.execute(
        text(
            "SELECT setval("
            "pg_get_serial_sequence(:table_name, 'id'), "
            f"COALESCE((SELECT MAX({_q('id')}) FROM {_q(spec.name)}), 1), "
            "true)"
        ),
        {"table_name": spec.name},
    )


def _check_point(lon: float | None, lat: float | None) -> None:
    if (lon is None) != (lat is None):
        raise ValueError("Укажите и долготу (lon), и широту (lat), либо оставьте обе пустыми.")
    if lon is not None and not -180 <= float(lon) <= 180:
        raise ValueError(f"Долгота lon={lon} вне диапазона [-180, 180].")
    if lat is not None and not -90 <= float(lat) <= 90:
        raise ValueError(f"Широта lat={lat} вне диапазона [-90, 90].")


def _cell(row: Any, column: str) -> Any:
    if isinstance(row, dict):
        return row.get(column)
    try:
        return row[column]
    except (KeyError, IndexError, TypeError):
        return None


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except TypeError:
        return False
    return isinstance(value, str) and not value.strip()


def _python(column: str, value: Any) -> Any:
    if _is_empty(value):
        return None
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
    kind = column_type(column)
    if kind == "int":
        if isinstance(value, str):
            # Число из поля или подпись выпадающего списка: «2 — Сотрудник», «3: дата / станция».
            match = re.fullmatch(r"(\d+)", value) or re.match(r"^(\d+)\s*[—\-:]", value)
            if match is None:
                raise ValueError(
                    f"Столбец «{column}»: ожидается целое число, получено «{value}»."
                )
            return int(match.group(1))
        if isinstance(value, Integral) and not isinstance(value, bool):
            return int(value)
        number = float(value)
        if number != int(number):
            raise ValueError(f"Столбец «{column}»: ожидается целое число.")
        return int(number)
    if kind == "float":
        if isinstance(value, str):
            number = float(value.replace(" ", "").replace(",", "."))
        else:
            number = float(value)
        return number
    if kind == "date":
        parsed = _as_date(value)
        if parsed is None:
            raise ValueError(f"Столбец «{column}»: некорректная дата «{value}».")
        return parsed
    if kind == "timestamptz":
        parsed = _as_datetime(value)
        if parsed is None:
            raise ValueError(f"Столбец «{column}»: некорректные дата и время «{value}».")
        return parsed
    return str(value).strip()


def _same(column: str, left: Any, right: Any) -> bool:
    a = _python(column, left)
    b = _python(column, right)
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    kind = column_type(column)
    if kind in {"int", "float"}:
        return float(a) == float(b)
    if kind == "date":
        return _as_date(a) == _as_date(b)
    if kind == "timestamptz":
        return _as_datetime(a) == _as_datetime(b)
    return str(a) == str(b)


def _as_date(value: Any) -> date | None:
    if _is_empty(value):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, pd.Timestamp):
        return value.date()
    text_value = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(text_value[:10] if fmt == "%Y-%m-%d" and len(text_value) >= 10 else text_value, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text_value.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _as_datetime(value: Any) -> datetime | None:
    if _is_empty(value):
        return None
    if isinstance(value, pd.Timestamp):
        value = value.to_pydatetime()
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    text_value = str(value).strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text_value)
    except ValueError:
        parsed = _as_date(text_value)
        if parsed is None:
            return None
        return datetime(parsed.year, parsed.month, parsed.day)
