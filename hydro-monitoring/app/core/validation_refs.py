"""Снимок ссылок и возможных дубликатов. Выполняет только SELECT."""

from sqlalchemy import text

from core.db import get_engine
from core.validation import ReferenceSnapshot

_CATALOGS = {
    "river": "SELECT name FROM river", "source": "SELECT name FROM data_sources",
    "person": "SELECT name FROM people", "parameter": "SELECT name FROM parameters",
    "unit": "SELECT name FROM units", "method": "SELECT name FROM methods",
}


def load_reference_snapshot(date_from, date_to) -> ReferenceSnapshot:
    """Ограничить поиск дубликатов датами импортируемых событий."""
    with get_engine().connect() as conn:
        catalogs = {key: list(conn.execute(text(sql)).scalars()) for key, sql in _CATALOGS.items()}
        stations = [tuple(row) for row in conn.execute(text(
            "SELECT s.name, r.name FROM stations s LEFT JOIN river r ON r.id=s.river_id"
        ))]
        rows = conn.execute(text("""
            SELECT e.event_date, s.name, r.name, ds.name, p.name, m.value
            FROM measurements m JOIN sampling_events e ON e.id=m.event_id
            JOIN stations s ON s.id=e.station_id LEFT JOIN river r ON r.id=s.river_id
            LEFT JOIN data_sources ds ON ds.id=e.source_id
            JOIN parameters p ON p.id=m.parameter_id
            WHERE e.event_date BETWEEN :date_from AND :date_to
        """), {"date_from": date_from, "date_to": date_to})
        return ReferenceSnapshot(catalogs, stations, {tuple(row) for row in rows})
