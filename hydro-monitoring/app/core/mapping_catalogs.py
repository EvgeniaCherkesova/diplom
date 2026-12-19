"""Чтение справочников для предложений при сопоставлении."""

from sqlalchemy import text

from core.db import get_engine

_QUERIES = {
    "river": "SELECT name FROM river ORDER BY name",
    "station": "SELECT name FROM stations WHERE name IS NOT NULL ORDER BY name",
    "parameter": "SELECT name FROM parameters ORDER BY name",
    "unit": "SELECT name FROM units ORDER BY name",
    "method": "SELECT name FROM methods ORDER BY name",
    "source": "SELECT name FROM data_sources ORDER BY name",
    "person": "SELECT name FROM people ORDER BY name",
}


def load_mapping_catalogs() -> dict[str, list[str]]:
    """Прочитать названия из существующих справочников без изменения БД."""
    with get_engine().connect() as connection:
        return {
            key: list(connection.execute(text(query)).scalars())
            for key, query in _QUERIES.items()
        }
