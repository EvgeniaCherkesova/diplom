"""Реестр таблиц: единственный источник имён столбцов для UI и CSV."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class TableSpec:
    name: str
    pk: str
    columns: list[str]
    required: list[str]
    geom: str | None = None
    readonly: list[str] = field(default_factory=list)
    title_ru: str = ""


# Справочники, для которых повторная загрузка CSV не создаёт дубликаты по name.
NAME_CONFLICT_TABLES = frozenset(
    {"role", "units", "methods", "parameters", "taxa", "river"}
)

# Столбец интерфейса -> таблица, на которую он ссылается.
FOREIGN_KEYS: dict[str, dict[str, str]] = {
    "people": {"role_id": "role"},
    "data_sources": {"lead_id": "people"},
    "stations": {"river_id": "river"},
    "sampling_events": {
        "station_id": "stations",
        "source_id": "data_sources",
        "person_id": "people",
    },
    "measurements": {
        "event_id": "sampling_events",
        "parameter_id": "parameters",
        "unit_id": "units",
        "method_id": "methods",
    },
    "taxa_occurrences": {
        "event_id": "sampling_events",
        "taxon_id": "taxa",
        "method_id": "methods",
    },
    "sediment_samples": {
        "event_id": "sampling_events",
        "method_id": "methods",
    },
}

QA_FLAGS = ("raw", "checked", "validated")

_INT_COLUMNS = {"count"}
_FLOAT_COLUMNS = {"value", "pdk_limit", "layer_depth", "lon", "lat"}
_DATE_COLUMNS = {"event_date", "period_start", "period_end"}


def column_type(column: str) -> str:
    """Логический тип столбца: int, float, date, timestamptz или text."""
    if column == "id" or column.endswith("_id") or column in _INT_COLUMNS:
        return "int"
    if column in _FLOAT_COLUMNS:
        return "float"
    if column in _DATE_COLUMNS:
        return "date"
    if column == "measured_at":
        return "timestamptz"
    return "text"


def geom_mode(spec: TableSpec) -> str | None:
    """point — lon/lat, wkt — текст WKT, иначе геометрии в UI нет."""
    if spec.geom is None:
        return None
    if "lon" in spec.columns and "lat" in spec.columns:
        return "point"
    if "wkt" in spec.columns:
        return "wkt"
    return None


def _spec(
    name: str,
    columns: list[str],
    required: list[str],
    title_ru: str,
    geom: str | None = None,
    readonly: list[str] | None = None,
) -> TableSpec:
    return TableSpec(
        name=name,
        pk="id",
        columns=columns,
        required=required,
        geom=geom,
        readonly=readonly if readonly is not None else ["id"],
        title_ru=title_ru,
    )


TABLE_LIST: list[TableSpec] = [
    _spec("role", ["id", "name"], ["name"], "Роли"),
    _spec(
        "people",
        ["id", "name", "role_id", "contact"],
        ["name"],
        "Люди",
    ),
    _spec(
        "data_sources",
        ["id", "name", "lead_id", "period_start", "period_end"],
        ["name"],
        "Источники данных",
    ),
    _spec(
        "river",
        ["id", "name", "wkt"],
        ["name"],
        "Реки",
        geom="geom",
        readonly=["id", "wkt"],
    ),
    _spec(
        "stations",
        ["id", "river_id", "name", "lon", "lat"],
        ["river_id"],
        "Станции",
        geom="geom",
    ),
    _spec("units", ["id", "name"], ["name"], "Единицы измерения"),
    _spec("methods", ["id", "name"], ["name"], "Методы"),
    _spec(
        "parameters",
        ["id", "name", "pdk_limit"],
        ["name"],
        "Параметры",
    ),
    _spec("taxa", ["id", "name"], ["name"], "Таксоны"),
    _spec(
        "sampling_events",
        ["id", "station_id", "event_date", "source_id", "person_id", "conditions"],
        ["station_id", "event_date"],
        "События отбора проб",
    ),
    _spec(
        "measurements",
        [
            "id",
            "event_id",
            "parameter_id",
            "value",
            "unit_id",
            "method_id",
            "qa_flag",
            "measured_at",
        ],
        ["event_id", "parameter_id", "value"],
        "Измерения",
        readonly=["id", "measured_at"],
    ),
    _spec(
        "taxa_occurrences",
        ["id", "event_id", "taxon_id", "count", "life_stage", "method_id"],
        ["event_id", "taxon_id"],
        "Встречаемость таксонов",
    ),
    _spec(
        "sediment_samples",
        ["id", "event_id", "layer_depth", "fraction", "method_id"],
        ["event_id"],
        "Донные отложения",
    ),
]

TABLES: dict[str, TableSpec] = {spec.name: spec for spec in TABLE_LIST}


def require_spec(name: str) -> TableSpec:
    try:
        return TABLES[name]
    except KeyError as exc:
        raise KeyError(f"Неизвестная таблица: {name}") from exc
