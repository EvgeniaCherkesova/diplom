"""Дымовая проверка схемы. Без доступной базы тест пропускается."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import quote_plus

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

EXPECTED_TABLES = {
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


def _load_env_file() -> None:
    path = Path(__file__).resolve().parents[1] / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _engine_for(host: str) -> Engine:
    user = quote_plus(os.environ["POSTGRES_USER"])
    password = quote_plus(os.environ["POSTGRES_PASSWORD"])
    database = quote_plus(os.environ["POSTGRES_DB"])
    port = os.environ.get("POSTGRES_PORT", "5432")
    url = f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{database}"
    return create_engine(url, pool_pre_ping=True)


def _connect_or_skip() -> Engine:
    _load_env_file()
    missing = [
        key
        for key in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB")
        if not os.environ.get(key)
    ]
    if missing:
        pytest.skip("Нет переменных окружения: " + ", ".join(missing))
    hosts = [os.environ.get("POSTGRES_HOST") or "localhost"]
    if hosts[0] not in {"localhost", "127.0.0.1"}:
        hosts.append("127.0.0.1")
    last_error: Exception | None = None
    for host in hosts:
        engine = _engine_for(host)
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return engine
        except (SQLAlchemyError, OSError) as exc:
            last_error = exc
            engine.dispose()
    pytest.skip(f"Нет подключения к БД: {last_error}")


@pytest.fixture(scope="module")
def engine() -> Engine:
    db = _connect_or_skip()
    yield db
    db.dispose()


def test_extensions_and_tables(engine: Engine) -> None:
    with engine.connect() as conn:
        extensions = set(
            conn.execute(text("SELECT extname FROM pg_extension")).scalars()
        )
        tables = set(
            conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            ).scalars()
        )
        hypertables = conn.execute(
            text(
                "SELECT COUNT(*) FROM timescaledb_information.hypertables "
                "WHERE hypertable_name = 'measurements'"
            )
        ).scalar()
    assert {"postgis", "timescaledb"} <= extensions
    assert EXPECTED_TABLES <= tables
    assert hypertables == 1


def test_measured_at_filled_from_event_date(engine: Engine) -> None:
    connection = engine.connect()
    transaction = connection.begin()
    try:
        river_id = connection.execute(
            text("INSERT INTO river (name) VALUES ('__smoke_river__') RETURNING id")
        ).scalar_one()
        station_id = connection.execute(
            text(
                "INSERT INTO stations (river_id, name) "
                "VALUES (:river_id, '__smoke_station__') RETURNING id"
            ),
            {"river_id": river_id},
        ).scalar_one()
        event_id = connection.execute(
            text(
                "INSERT INTO sampling_events (station_id, event_date) "
                "VALUES (:station_id, DATE '2024-06-12') RETURNING id"
            ),
            {"station_id": station_id},
        ).scalar_one()
        connection.execute(
            text(
                "INSERT INTO measurements (event_id, parameter_id, value) "
                "VALUES (:event_id, (SELECT id FROM parameters WHERE name = 'pH' LIMIT 1), 7.1)"
            ),
            {"event_id": event_id},
        )
        measured = connection.execute(
            text(
                "SELECT m.measured_at::date = e.event_date "
                "FROM measurements AS m "
                "JOIN sampling_events AS e ON e.id = m.event_id "
                "WHERE m.event_id = :event_id"
            ),
            {"event_id": event_id},
        ).scalar_one()
        assert measured is True
    finally:
        transaction.rollback()
        connection.close()
