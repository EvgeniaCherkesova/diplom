"""Сопоставление исходных заголовков и шаблоны импорта измерений."""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

FIELDS = {
    "river": "Река",
    "station": "Станция",
    "event_date": "Дата отбора",
    "source": "Источник данных",
    "person": "Ответственный",
    "conditions": "Условия",
    "parameter": "Показатель",
    "value": "Значение",
    "unit": "Единица измерения",
    "method": "Метод",
    "event_key": "Код события в исходном файле",
}
COMMON_FIELDS = ("river", "station", "event_date", "source", "person", "conditions", "event_key")
LONG_FIELDS = (*COMMON_FIELDS, "parameter", "value", "unit", "method")
ALIASES = {
    "river": ("река", "речка", "river name"),
    "station": ("станция", "пункт", "пост", "пункт отбора", "station name", "site", "site name"),
    "event_date": ("дата", "дата отбора", "дата пробы", "дата измерения", "date", "sampling date"),
    "source": ("источник", "источник данных", "data source", "project"),
    "person": ("ответственный", "исполнитель", "исследователь", "responsible person", "operator"),
    "conditions": ("условия", "погода", "sampling conditions", "weather"),
    "parameter": ("показатель", "параметр", "вещество", "parameter name", "analyte"),
    "value": ("значение", "результат", "концентрация", "result", "measurement value"),
    "unit": ("единица", "единица измерения", "ед изм", "units", "unit of measure"),
    "method": ("метод", "методика", "analysis method"),
    "event_key": ("код события", "код пробы", "sample id", "event id", "sample code"),
}


def normalize_name(value: str) -> str:
    """Сравнить заголовки без учёта регистра, пробелов и пунктуации."""
    value = unicodedata.normalize("NFKC", str(value)).casefold().replace("ё", "е")
    return "".join(char for char in value if char.isalnum())


@dataclass(frozen=True)
class Suggestion:
    source: str | None
    kind: str
    candidates: tuple[str, ...] = ()


def suggest_fields(columns: list[str], fields: tuple[str, ...]) -> dict[str, Suggestion]:
    """Автовыбор только при единственном точном совпадении или синониме."""
    result: dict[str, Suggestion] = {}
    for target in fields:
        names = {normalize_name(name) for name in (target, FIELDS[target], *ALIASES[target])}
        literal = [column for column in columns if column == target or column == FIELDS[target]]
        if len(literal) == 1:
            result[target] = Suggestion(literal[0], "точное совпадение")
            continue
        if len(literal) > 1:
            result[target] = Suggestion(None, "неоднозначно", tuple(literal))
            continue
        exact = [column for column in columns if normalize_name(column) in names]
        if len(exact) == 1:
            result[target] = Suggestion(exact[0], "совпадение")
        elif exact:
            result[target] = Suggestion(None, "неоднозначно", tuple(exact))
        else:
            scores = sorted(
                ((max(SequenceMatcher(None, normalize_name(col), name).ratio() for name in names), col)
                 for col in columns), reverse=True,
            )
            candidates = tuple(col for score, col in scores[:3] if score >= 0.65)
            result[target] = Suggestion(None, "проверьте" if candidates else "нет совпадений", candidates)
    return result


def suggest_dictionary(value: str, names: list[str]) -> Suggestion:
    """Предложить значение справочника. Нечёткие совпадения требуют выбора."""
    # Названия веществ чувствительны к регистру и знакам. Сходство требует подтверждения.
    exact = [name for name in names if name.strip() == value.strip()]
    if len(exact) == 1:
        return Suggestion(exact[0], "совпадение")
    if exact:
        return Suggestion(None, "неоднозначно", tuple(exact))
    scores = sorted(
        ((SequenceMatcher(None, normalize_name(value), normalize_name(name)).ratio(), name)
         for name in names), reverse=True,
    )
    return Suggestion(None, "проверьте", tuple(name for score, name in scores[:3] if score >= 0.65))


@dataclass
class MappingTemplate:
    layout: str
    fields: dict[str, str] = field(default_factory=dict)
    measures: dict[str, str] = field(default_factory=dict)
    resolutions: dict[str, dict[str, str]] = field(default_factory=dict)
    defaults: dict[str, str] = field(default_factory=dict)

    def validate(self, columns: list[str]) -> list[str]:
        if self.layout not in {"long", "wide"}:
            return ["Неизвестный формат таблицы."]
        allowed = set(LONG_FIELDS if self.layout == "long" else (*COMMON_FIELDS, "unit", "method"))
        errors = []
        if set(self.fields) - allowed:
            errors.append("Шаблон содержит неизвестные целевые поля.")
        required = {"station", "event_date"} | ({"parameter", "value"} if self.layout == "long" else set())
        missing = required - self.fields.keys() - {key for key, value in self.defaults.items() if value.strip()}
        if missing:
            errors.append("Не сопоставлены поля: " + ", ".join(FIELDS[key] for key in sorted(missing)))
        if set(self.defaults) - (set(COMMON_FIELDS) | {"unit", "method"}):
            errors.append("Неизвестные общие поля.")
        if self.layout == "wide" and not self.measures:
            errors.append("Выберите хотя бы один столбец показателя.")
        if self.layout == "long" and self.measures:
            errors.append("Столбцы показателей допустимы только для широкого формата.")
        used = [*self.fields.values(), *self.measures]
        if set(used) - set(columns):
            errors.append("В файле отсутствуют столбцы: " + ", ".join(sorted(set(used) - set(columns))))
        if len(used) != len(set(used)):
            errors.append("Один исходный столбец сопоставлен несколько раз.")
        if any(not value.strip() for value in self.measures.values()):
            errors.append("Для каждого столбца показателя укажите название.")
        return errors

    def to_json(self) -> str:
        return json.dumps({"version": 1, "layout": self.layout, "fields": self.fields,
                           "measures": self.measures, "resolutions": self.resolutions,
                           "defaults": self.defaults}, ensure_ascii=False, indent=2)

    @classmethod
    def from_json(cls, data: bytes) -> MappingTemplate:
        if len(data) > 100_000:
            raise ValueError("Шаблон слишком большой.")
        obj = json.loads(data.decode("utf-8-sig"))
        if not isinstance(obj, dict) or obj.get("version") != 1 or obj.get("layout") not in ("long", "wide"):
            raise ValueError("Неверный формат шаблона.")
        for key in ("fields", "measures"):
            value = obj.get(key)
            if not isinstance(value, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()):
                raise ValueError("Неверное сопоставление в шаблоне.")
        resolutions = obj.get("resolutions", {})
        if not isinstance(resolutions, dict) or not all(
            key in ("river", "station", "parameter", "unit", "method", "source", "person")
            and isinstance(mapping, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in mapping.items())
            for key, mapping in resolutions.items()
        ):
            raise ValueError("Неверные соответствия справочников.")
        defaults = obj.get("defaults", {})
        if not isinstance(defaults, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in defaults.items()):
            raise ValueError("Неверные общие значения.")
        return cls(obj["layout"], obj["fields"], obj["measures"], resolutions, defaults)
