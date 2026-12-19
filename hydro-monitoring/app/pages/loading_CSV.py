"""Загрузка CSV в выбранную таблицу."""

from __future__ import annotations

import pandas as pd
import streamlit as st
from core import page_state as ps

from core.csv_import import load, read_csv, validate
from core.registry import TABLE_LIST, TableSpec, column_type

st.set_page_config(page_title="Загрузка CSV", layout="wide")
ps.init("loading_csv")


def _example_cell(column: str) -> str:
    samples = {
        "name": "Обь",
        "contact": "user@example.org",
        "conditions": "ясно",
        "fraction": "песок",
        "life_stage": "личинка",
        "qa_flag": "raw",
        "lon": "82.93",
        "lat": "55.01",
        "value": "7.8",
        "count": "10",
        "pdk_limit": "45",
        "layer_depth": "0.10",
        "event_date": "2024-06-12",
        "period_start": "2024-05-01",
        "period_end": "2024-09-30",
    }
    if column in samples:
        return samples[column]
    if column in {"id", "measured_at", "wkt"}:
        return ""
    if column_type(column) == "int":
        return "1"
    return ""


def _show_hint(spec: TableSpec) -> None:
    labels = []
    for column in spec.columns:
        mark = " *" if column in spec.required else ""
        labels.append(f"`{column}`{mark}")
    st.markdown("Столбцы: " + ", ".join(labels))
    st.caption(
        "* — обязательный столбец. Разделитель запятая или точка с запятой, "
        "кодировка UTF-8 или CP1251, десятичная запятая допустима. "
        "Если столбца id нет, его задаёт база. Для справочников повтор имени не создаёт дубликат."
    )
    if spec.name == "measurements":
        st.caption("Для measurements столбец measured_at можно не включать: база заполнит его датой события из event_id.")
    example = (
        ",".join(spec.columns)
        + "\n"
        + ",".join(_example_cell(column) for column in spec.columns)
    )
    st.code(example, language="csv")


st.title("Загрузка CSV")

spec = TABLE_LIST[
    ps.selectbox(
        "Таблица",
        range(len(TABLE_LIST)),
        format_func=lambda index: TABLE_LIST[index].title_ru,
    )
]

_show_hint(spec)
st.download_button(
    "Скачать шаблон CSV",
    data=(",".join(spec.columns) + "\n").encode("utf-8-sig"),
    file_name=f"{spec.name}_template.csv",
    mime="text/csv",
)

uploaded = ps.file_uploader("CSV-файл", type=["csv"], key=f"up-{spec.name}")
if uploaded is None:
    st.stop()

try:
    raw = read_csv(uploaded)
except Exception as exc:
    st.error(f"Не удалось прочитать файл: {exc}")
    st.stop()

st.subheader("Предпросмотр")
preview = raw.head(20)
st.dataframe(preview, hide_index=True, use_container_width=True)
if len(raw) > 20:
    st.caption(f"Показаны первые 20 строк из {len(raw)}.")

frame = raw.copy()
errors = validate(spec, frame)
if errors:
    st.error(f"Найдено ошибок: {len(errors)}.")
    for message in errors[:50]:
        st.markdown(f"- {message}")
    if len(errors) > 50:
        st.caption("Показаны первые 50 ошибок.")
else:
    st.success("Файл прошёл проверку.")

if st.button("Загрузить в БД", disabled=bool(errors), type="primary"):
    try:
        inserted = load(spec, frame)
    except Exception as exc:
        st.error(str(exc))
    else:
        st.success(f"Вставлено строк: {inserted}.")
