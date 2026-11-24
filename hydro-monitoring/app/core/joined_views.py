"""Read-only wide views that resolve foreign keys to human-readable values."""

from __future__ import annotations

import pandas as pd
from sqlalchemy import text

from core.db import get_engine


VIEWS: dict[str, tuple[str, str]] = {
    "Измерения": (
        "measurements",
        """SELECT m.id AS measurement_id, e.event_date AS event_date,
                  r.name AS river, s.name AS station,
                  ds.name AS data_source, p.name AS responsible_person,
                  e.conditions AS conditions, prm.name AS parameter,
                  m.value AS value, u.name AS unit, md.name AS method,
                  m.qa_flag AS qa_flag, m.measured_at AS measured_at
           FROM measurements m
           JOIN sampling_events e ON e.id=m.event_id
           JOIN stations s ON s.id=e.station_id
           LEFT JOIN river r ON r.id=s.river_id
           LEFT JOIN data_sources ds ON ds.id=e.source_id
           LEFT JOIN people p ON p.id=e.person_id
           JOIN parameters prm ON prm.id=m.parameter_id
           LEFT JOIN units u ON u.id=m.unit_id
           LEFT JOIN methods md ON md.id=m.method_id""",
    ),
    "Встречаемость таксонов": (
        "taxa_occurrences",
        """SELECT t.id AS occurrence_id, e.event_date AS event_date,
                  r.name AS river, s.name AS station,
                  ds.name AS data_source, p.name AS responsible_person,
                  e.conditions AS conditions, tx.name AS taxon,
                  t.count AS count, t.life_stage AS life_stage, md.name AS method
           FROM taxa_occurrences t
           JOIN sampling_events e ON e.id=t.event_id
           JOIN stations s ON s.id=e.station_id
           LEFT JOIN river r ON r.id=s.river_id
           LEFT JOIN data_sources ds ON ds.id=e.source_id
           LEFT JOIN people p ON p.id=e.person_id
           JOIN taxa tx ON tx.id=t.taxon_id
           LEFT JOIN methods md ON md.id=t.method_id""",
    ),
    "Донные отложения": (
        "sediment_samples",
        """SELECT d.id AS sample_id, e.event_date AS event_date,
                  r.name AS river, s.name AS station,
                  ds.name AS data_source, p.name AS responsible_person,
                  e.conditions AS conditions, d.layer_depth AS layer_depth,
                  d.fraction AS fraction, md.name AS method
           FROM sediment_samples d
           JOIN sampling_events e ON e.id=d.event_id
           JOIN stations s ON s.id=e.station_id
           LEFT JOIN river r ON r.id=s.river_id
           LEFT JOIN data_sources ds ON ds.id=e.source_id
           LEFT JOIN people p ON p.id=e.person_id
           LEFT JOIN methods md ON md.id=d.method_id""",
    ),
}


def fetch_joined_view(label: str) -> pd.DataFrame:
    """Load a joined view; labels and SQL are selected only from VIEWS."""
    try:
        _, query = VIEWS[label]
    except KeyError as exc:
        raise ValueError("Неизвестная сводная таблица.") from exc
    return pd.read_sql(text(query + " ORDER BY event_date DESC"), get_engine())
