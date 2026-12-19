"""Кандидаты событий для явного выбора пользователем."""

from sqlalchemy import text
from sqlalchemy.engine import Engine


def event_candidates(engine: Engine, events) -> dict[str, list[tuple[int, str]]]:
    """Дата и станция ограничивают поиск кандидатов и не определяют идентичность события."""
    result = {}
    with engine.connect() as conn:
        for event in events.itertuples(index=False):
            rows = conn.execute(text("""SELECT e.id, e.conditions, p.name AS person, d.name AS source
                FROM sampling_events e JOIN stations s ON s.id=e.station_id
                JOIN river r ON r.id=s.river_id LEFT JOIN people p ON p.id=e.person_id
                LEFT JOIN data_sources d ON d.id=e.source_id
                WHERE s.name=:station AND r.name=:river AND e.event_date=:date ORDER BY e.id"""),
                {"station": event.station, "river": event.river, "date": event.event_date}).mappings()
            result[event.event_ref] = [(r["id"], f"ID {r['id']} · {r['source'] or 'без источника'} · "
                                       f"{r['person'] or 'без ответственного'} · {r['conditions'] or ''}") for r in rows]
    return result
