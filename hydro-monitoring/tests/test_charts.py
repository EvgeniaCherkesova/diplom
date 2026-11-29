"""Преобразования для графиков без подключения к базе."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from core.charts import (
    PREPARED_COLUMNS,
    aggregate_measurements,
    pdk_limits,
    prepare_measurements,
    station_summary,
)

TZ = timezone(timedelta(hours=7))


def _row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "measured_at": datetime(2024, 6, 3, 9, 30, tzinfo=TZ),
        "value": 7.6,
        "qa_flag": "checked",
        "parameter_id": 1,
        "parameter": "pH",
        "pdk_limit": None,
        "unit": "ед. pH",
        "river_id": 1,
        "river": "Обь",
        "station_id": 1,
        "station": "Новосибирск",
    }
    row.update(overrides)
    return row


def _prepared(rows: list[dict[str, object]]) -> pd.DataFrame:
    return prepare_measurements(pd.DataFrame(rows))


def test_prepare_keeps_local_time_and_builds_series() -> None:
    frame = _prepared([_row()])
    assert frame.loc[0, "measured_at"] == pd.Timestamp("2024-06-03 09:30:00")
    assert frame.loc[0, "measured_at"].tzinfo is None
    assert frame.loc[0, "series"] == "pH (ед. pH) — Новосибирск"


def test_prepare_sorts_and_drops_empty_values() -> None:
    frame = _prepared(
        [
            _row(
                measured_at=datetime(2024, 6, 5, 10, tzinfo=TZ),
                value=8.0,
                station_id=2,
                station="Бердск",
            ),
            _row(value=float("nan")),
            _row(measured_at=datetime(2024, 6, 4, 10, tzinfo=TZ), value=7.2),
        ]
    )
    assert list(frame["measured_at"]) == [
        pd.Timestamp("2024-06-04 10:00"),
        pd.Timestamp("2024-06-05 10:00"),
    ]


def test_prepare_empty_frame_has_expected_columns() -> None:
    frame = prepare_measurements(pd.DataFrame())
    assert frame.empty
    assert list(frame.columns) == PREPARED_COLUMNS


def test_daily_aggregation_averages_same_station() -> None:
    frame = _prepared(
        [
            _row(value=7.0),
            _row(value=8.0, measured_at=datetime(2024, 6, 3, 14, 0, tzinfo=TZ)),
        ]
    )
    aggregated = aggregate_measurements(frame, "D", "mean")
    assert len(aggregated) == 1
    assert aggregated.loc[0, "value"] == pytest.approx(7.5)
    assert aggregated.loc[0, "n"] == 2
    assert aggregated.loc[0, "period"] == pd.Timestamp("2024-06-03")


def test_week_and_month_buckets_start_at_boundary() -> None:
    frame = _prepared(
        [_row(measured_at=datetime(2024, 6, 5, 9, 30, tzinfo=TZ))]
    )
    weekly = aggregate_measurements(frame, "W", "mean")
    monthly = aggregate_measurements(frame, "M", "mean")
    assert weekly.loc[0, "period"] == pd.Timestamp("2024-06-03")
    assert monthly.loc[0, "period"] == pd.Timestamp("2024-06-01")


def test_aggregation_keeps_stations_apart() -> None:
    frame = _prepared(
        [
            _row(value=7.0),
            _row(
                value=9.0,
                station_id=2,
                station="Бердск",
                measured_at=datetime(2024, 6, 3, 11, 0, tzinfo=TZ),
            ),
        ]
    )
    aggregated = aggregate_measurements(frame, "D", "max")
    assert set(aggregated["station"]) == {"Новосибирск", "Бердск"}
    assert len(aggregated) == 2


def test_station_summary_counts_and_aggregates() -> None:
    frame = _prepared(
        [
            _row(value=7.0),
            _row(value=8.0, measured_at=datetime(2024, 6, 4, 9, 30, tzinfo=TZ)),
            _row(
                value=9.0,
                station_id=2,
                station="Бердск",
                measured_at=datetime(2024, 6, 5, 9, 30, tzinfo=TZ),
            ),
        ]
    )
    summary = station_summary(frame, "mean").set_index("station")
    assert summary.loc["Новосибирск", "value"] == pytest.approx(7.5)
    assert summary.loc["Новосибирск", "n"] == 2
    assert summary.loc["Бердск", "value"] == pytest.approx(9.0)
    assert summary.loc["Бердск", "n"] == 1
    assert summary.loc["Новосибирск", "last"] == pd.Timestamp("2024-06-04 09:30")


def test_pdk_limits_drop_empty_and_duplicates() -> None:
    frame = _prepared(
        [
            _row(),
            _row(parameter="Нитраты", unit="мг/л", pdk_limit=45.0),
            _row(parameter="Нитраты", unit="мг/л", pdk_limit=45.0),
        ]
    )
    limits = pdk_limits(frame)
    assert list(limits["parameter"]) == ["Нитраты"]
    assert limits.loc[0, "pdk_limit"] == pytest.approx(45.0)


def test_invalid_period_and_aggregation_raise() -> None:
    frame = _prepared([_row()])
    with pytest.raises(ValueError):
        aggregate_measurements(frame, "Y", "mean")
    with pytest.raises(ValueError):
        aggregate_measurements(frame, "D", "median")
    with pytest.raises(ValueError):
        station_summary(frame, "sum")


def test_aggregate_empty_frame_keeps_columns() -> None:
    aggregated = aggregate_measurements(pd.DataFrame(), "D", "mean")
    assert aggregated.empty
    assert {"period", "value", "n"} <= set(aggregated.columns)
