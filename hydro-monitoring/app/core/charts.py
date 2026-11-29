"""Данные и преобразования для графиков по таблице measurements."""

from __future__ import annotations

from datetime import date
from typing import Any, Sequence

import pandas as pd
from sqlalchemy import bindparam, text

from core.db import get_engine

# Интерактивный график не рассчитан на сотни тысяч точек: выборка ограничена.
MAX_ROWS = 20000

# Подпись в интерфейсе -> шаг группировки для pandas.
PERIODS: dict[str, str | None] = {
    "Без усреднения": None,
    "День": "D",
    "Неделя": "W",
    "Месяц": "M",
}

# Подпись в интерфейсе -> функция агрегации pandas.
AGGREGATIONS: dict[str, str] = {
    "Среднее": "mean",
    "Максимум": "max",
    "Минимум": "min",
}

SERIES_SEPARATOR = " — "

PREPARED_COLUMNS = [
    "measured_at",
    "value",
    "qa_flag",
    "parameter_id",
    "parameter",
    "pdk_limit",
    "unit",
    "river_id",
    "river",
    "station_id",
    "station",
    "series",
]


def load_parameter_options() -> pd.DataFrame:
    """Параметры с самой частой единицей измерения и признаком наличия данных."""
    sql = """
        SELECT p.id,
               p.name,
               p.pdk_limit,
               (SELECT u.name
                  FROM measurements AS m
                  JOIN units AS u ON u.id = m.unit_id
                 WHERE m.parameter_id = p.id
                 GROUP BY u.name
                 ORDER BY COUNT(*) DESC, u.name
                 LIMIT 1) AS unit,
               EXISTS (
                   SELECT 1 FROM measurements AS m WHERE m.parameter_id = p.id
               ) AS has_data
        FROM parameters AS p
        ORDER BY p.name
    """
    return pd.read_sql(text(sql), get_engine())


def load_river_options() -> pd.DataFrame:
    return pd.read_sql(
        text("SELECT id, name FROM river ORDER BY name"),
        get_engine(),
    )


def load_station_options() -> pd.DataFrame:
    sql = """
        SELECT s.id,
               COALESCE(NULLIF(btrim(s.name), ''), 'станция ' || s.id) AS name,
               s.river_id,
               COALESCE(r.name, '') AS river
        FROM stations AS s
        LEFT JOIN river AS r ON r.id = s.river_id
        ORDER BY r.name NULLS LAST, s.name
    """
    return pd.read_sql(text(sql), get_engine())


def load_date_bounds() -> tuple[date, date] | None:
    """Минимальная и максимальная даты измерений; None, если таблица пуста."""
    sql = """
        SELECT MIN(measured_at)::date AS date_from,
               MAX(measured_at)::date AS date_to
        FROM measurements
    """
    with get_engine().connect() as conn:
        row = conn.execute(text(sql)).one()
    if row.date_from is None:
        return None
    return row.date_from, row.date_to


def load_measurements(
    parameter_ids: Sequence[int],
    *,
    river_ids: Sequence[int] = (),
    station_ids: Sequence[int] = (),
    date_from: date | None = None,
    date_to: date | None = None,
    qa_flags: Sequence[str] = (),
    limit: int = MAX_ROWS,
) -> pd.DataFrame:
    """Сырые измерения с подписями связей. Все значения фильтров — параметры запроса."""
    parameter_ids = [int(value) for value in parameter_ids]
    if not parameter_ids:
        raise ValueError("Не выбран ни один параметр.")

    conditions = ["prm.id IN :parameter_ids"]
    params: dict[str, Any] = {"parameter_ids": parameter_ids}
    expanding = ["parameter_ids"]

    if river_ids:
        conditions.append("r.id IN :river_ids")
        params["river_ids"] = [int(value) for value in river_ids]
        expanding.append("river_ids")
    if station_ids:
        conditions.append("s.id IN :station_ids")
        params["station_ids"] = [int(value) for value in station_ids]
        expanding.append("station_ids")
    if qa_flags:
        conditions.append("m.qa_flag IN :qa_flags")
        params["qa_flags"] = [str(value) for value in qa_flags]
        expanding.append("qa_flags")
    if date_from is not None:
        conditions.append("m.measured_at >= CAST(:date_from AS date)")
        params["date_from"] = date_from
    if date_to is not None:
        conditions.append("m.measured_at < CAST(:date_to AS date) + 1")
        params["date_to"] = date_to

    sql = f"""
        SELECT m.measured_at,
               m.value,
               m.qa_flag,
               prm.id AS parameter_id,
               prm.name AS parameter,
               prm.pdk_limit,
               u.name AS unit,
               r.id AS river_id,
               COALESCE(r.name, '') AS river,
               s.id AS station_id,
               COALESCE(NULLIF(btrim(s.name), ''), 'станция ' || s.id) AS station
        FROM measurements AS m
        JOIN sampling_events AS e ON e.id = m.event_id
        JOIN stations AS s ON s.id = e.station_id
        LEFT JOIN river AS r ON r.id = s.river_id
        JOIN parameters AS prm ON prm.id = m.parameter_id
        LEFT JOIN units AS u ON u.id = m.unit_id
        WHERE {" AND ".join(conditions)}
        ORDER BY m.measured_at, prm.name, s.name
        LIMIT :limit
    """
    params["limit"] = max(1, min(int(limit), 100000))
    statement = text(sql).bindparams(
        *(bindparam(name, expanding=True) for name in expanding)
    )
    return pd.read_sql(statement, get_engine(), params=params)


def prepare_measurements(frame: pd.DataFrame) -> pd.DataFrame:
    """Привести выборку к виду для графиков: без часового пояса, с подписью ряда."""
    if frame is None or frame.empty:
        return pd.DataFrame(columns=PREPARED_COLUMNS)
    out = frame.copy()
    out["measured_at"] = pd.to_datetime(
        [_naive_timestamp(value) for value in out["measured_at"]]
    )
    out["value"] = pd.to_numeric(out["value"], errors="coerce")
    out = out.dropna(subset=["measured_at", "value"])
    for column in ("parameter", "unit", "river", "station", "qa_flag"):
        out[column] = out[column].fillna("").astype(str)
    out["series"] = [
        _series_label(parameter, unit, station)
        for parameter, unit, station in zip(
            out["parameter"], out["unit"], out["station"]
        )
    ]
    return out.sort_values(
        ["measured_at", "parameter", "station"], kind="stable"
    ).reset_index(drop=True)


def aggregate_measurements(
    frame: pd.DataFrame, period: str | None, aggfunc: str
) -> pd.DataFrame:
    """Усреднить (или взять max/min) значения по интервалу, параметру и станции."""
    if aggfunc not in AGGREGATIONS.values():
        raise ValueError(f"Неизвестная агрегация: {aggfunc}")
    if period is not None and period not in set(PERIODS.values()) - {None}:
        raise ValueError(f"Неизвестный интервал: {period}")
    if frame is None or frame.empty:
        return pd.DataFrame(
            columns=[
                "parameter",
                "unit",
                "river",
                "station",
                "series",
                "period",
                "value",
                "n",
            ]
        )
    grouped = frame.assign(period=_bucket(frame["measured_at"], period))
    keys = ["parameter", "unit", "river", "station", "series", "period"]
    result = (
        grouped.groupby(keys, dropna=False)
        .agg(value=("value", aggfunc), n=("value", "size"))
        .reset_index()
    )
    return result.sort_values(
        ["parameter", "station", "period"], kind="stable"
    ).reset_index(drop=True)


def station_summary(frame: pd.DataFrame, aggfunc: str) -> pd.DataFrame:
    """Одно значение на станцию: среднее, максимум или минимум за период."""
    if aggfunc not in AGGREGATIONS.values():
        raise ValueError(f"Неизвестная агрегация: {aggfunc}")
    if frame is None or frame.empty:
        return pd.DataFrame(
            columns=[
                "parameter",
                "unit",
                "river",
                "station",
                "value",
                "n",
                "first",
                "last",
            ]
        )
    keys = ["parameter", "unit", "river", "station"]
    result = (
        frame.groupby(keys, dropna=False)
        .agg(
            value=("value", aggfunc),
            n=("value", "size"),
            first=("measured_at", "min"),
            last=("measured_at", "max"),
        )
        .reset_index()
    )
    return result.sort_values(
        ["parameter", "value"], ascending=[True, False], kind="stable"
    ).reset_index(drop=True)


def pdk_limits(frame: pd.DataFrame) -> pd.DataFrame:
    """Заполненные ПДК по параметрам без повторов."""
    columns = ["parameter", "unit", "pdk_limit"]
    if frame is None or frame.empty:
        return pd.DataFrame(columns=columns)
    result = frame[columns].dropna(subset=["pdk_limit"]).drop_duplicates()
    return result.sort_values("parameter", kind="stable").reset_index(drop=True)


def _bucket(values: pd.Series, period: str | None) -> pd.Series:
    if period is None:
        return values
    if period == "D":
        return values.dt.floor("D")
    if period == "W":
        # Неделя начинается в понедельник: W-SUN — неделя, заканчивающаяся воскресеньем.
        return values.dt.to_period("W-SUN").dt.start_time
    if period == "M":
        return values.dt.to_period("M").dt.start_time
    raise ValueError(f"Неизвестный интервал: {period}")


def _series_label(parameter: str, unit: str, station: str) -> str:
    head = f"{parameter} ({unit})" if unit else parameter
    return f"{head}{SERIES_SEPARATOR}{station}" if station else head


def _naive_timestamp(value: Any) -> pd.Timestamp:
    """Дата без часового пояса — в том виде, в каком её вернула база."""
    if value is None or value is pd.NaT:
        return pd.NaT
    try:
        if pd.isna(value):
            return pd.NaT
    except (TypeError, ValueError):
        pass
    try:
        stamp = pd.Timestamp(value)
    except (TypeError, ValueError):
        return pd.NaT
    if stamp.tzinfo is not None:
        stamp = stamp.tz_localize(None)
    return stamp
