"""Просмотр страницы таблицы и сохранение правок."""

from __future__ import annotations

import math
from typing import Any

import pandas as pd
import streamlit as st
from core import page_state as ps

from core.crud import apply_changes, count_rows, fetch_fk_options, fetch_table
from core.db import public_db_error
from core.registry import FOREIGN_KEYS, QA_FLAGS, TABLE_LIST, TableSpec, column_type
from core.joined_views import VIEWS, fetch_joined_view

st.set_page_config(page_title="Просмотр и редактирование", layout="wide")
ps.init("view")


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except TypeError:
        return False
    return isinstance(value, str) and not value.strip()


def _fk_option(target_table: str, key: int, label: str) -> str:
    """Подпись пункта списка. Для события отбора: «id: дата / станция»."""
    if target_table == "sampling_events":
        return f"{key}: {label}"
    return f"{key} — {label}"


def _fk_label(value: Any, labels: dict[int, str], target_table: str) -> str:
    if _is_empty(value):
        return ""
    key = int(value)
    label = labels.get(key)
    if label is None:
        return str(key)
    return _fk_option(target_table, key, label)


def _to_editor(
    spec: TableSpec, frame: pd.DataFrame, fk_maps: dict[str, dict[int, str]]
) -> pd.DataFrame:
    view = frame.copy()
    foreign = FOREIGN_KEYS.get(spec.name, {})
    for column in spec.columns:
        if column in foreign:
            target = foreign[column]
            labels = fk_maps.get(column, {})
            view[column] = pd.Series(
                [_fk_label(value, labels, target) for value in view[column]],
                index=view.index,
                dtype="object",
            )
        elif column_type(column) == "int":
            view[column] = [None if _is_empty(value) else int(value) for value in view[column]]
        elif column_type(column) == "float":
            view[column] = [None if _is_empty(value) else float(value) for value in view[column]]
        elif column_type(column) == "timestamptz":
            view[column] = [
                "" if _is_empty(value) else value.isoformat() for value in view[column]
            ]
        elif column_type(column) == "text":
            view[column] = pd.Series(
                ["" if _is_empty(value) else str(value) for value in view[column]],
                index=view.index,
                dtype="object",
            )
    return view


def _column_config(
    spec: TableSpec, fk_maps: dict[str, dict[int, str]], view: pd.DataFrame
) -> dict[str, Any]:
    config: dict[str, Any] = {}
    foreign = FOREIGN_KEYS.get(spec.name, {})
    for column in spec.columns:
        if column in foreign:
            target = foreign[column]
            options = [""]
            for key, label in sorted(fk_maps.get(column, {}).items()):
                options.append(_fk_option(target, key, label))
            for current in view[column].tolist():
                if current and current not in options:
                    options.append(str(current))
            config[column] = st.column_config.SelectboxColumn(column, options=options)
        elif column == "qa_flag":
            config[column] = st.column_config.SelectboxColumn(column, options=list(QA_FLAGS))
        elif column_type(column) == "int":
            config[column] = st.column_config.NumberColumn(column, step=1)
        elif column == "lon":
            config[column] = st.column_config.NumberColumn(column, help="Долгота WGS84, от -180 до 180")
        elif column == "lat":
            config[column] = st.column_config.NumberColumn(column, help="Широта WGS84, от -90 до 90")
        elif column_type(column) == "float":
            config[column] = st.column_config.NumberColumn(column)
        elif column_type(column) == "date":
            config[column] = st.column_config.DateColumn(column, format="YYYY-MM-DD")
        else:
            config[column] = st.column_config.TextColumn(column)
    return config


st.title("Просмотр и редактирование")

if "rev" not in st.session_state:
    st.session_state["rev"] = 0
flash = st.session_state.pop("flash", None)
if flash:
    st.success(flash)

display_choices = ["Физические таблицы", *VIEWS.keys()]
display_mode = ps.selectbox("Представление", display_choices)
if display_mode != "Физические таблицы":
    st.subheader(display_mode)
    source_table, _ = VIEWS[display_mode]
    try:
        joined = fetch_joined_view(display_mode)
    except Exception as exc:
        st.error(public_db_error(exc))
        st.stop()
    st.caption(f"Сводное представление по таблице {source_table}; значения связей показаны текстом.")
    filter_columns = [
        column for column in (
            "river", "station", "parameter", "taxon", "fraction", "method",
            "unit", "data_source", "responsible_person", "qa_flag",
        ) if column in joined.columns and joined[column].notna().any()
    ]
    filters = st.columns(min(3, max(1, len(filter_columns) + 1)))
    selected_values: dict[str, list[Any]] = {}
    for index, column in enumerate(filter_columns):
        options = sorted(joined[column].dropna().astype(str).unique().tolist())
        selected_values[column] = ps.multiselect(
            column.replace("_", " ").capitalize(), options, container=filters[index % len(filters)], key=f"joined-{source_table}-{column}"
        )
    if "event_date" in joined.columns and not joined.empty:
        dates = pd.to_datetime(joined["event_date"], errors="coerce").dropna()
        if not dates.empty:
            date_col = filters[len(filter_columns) % len(filters)]
            date_range = ps.date_input(
                "Дата события",
                container=date_col,
                value=(dates.min().date(), dates.max().date()),
                key=f"joined-{source_table}-date",
            )
            if isinstance(date_range, tuple) and len(date_range) == 2:
                joined = joined[
                    pd.to_datetime(joined["event_date"]).dt.date.between(date_range[0], date_range[1])
                ]
    for column, values in selected_values.items():
        if values:
            joined = joined[joined[column].astype(str).isin(values)]
    st.caption(f"Строк после фильтрации: {len(joined)}")
    st.dataframe(joined, hide_index=True, use_container_width=True)
    st.download_button(
        "Скачать сводную таблицу CSV",
        data=joined.to_csv(index=False, na_rep="").encode("utf-8-sig"),
        file_name=f"{source_table}_joined.csv",
        mime="text/csv",
    )
    st.stop()

spec = TABLE_LIST[
    ps.selectbox(
        "Таблица",
        range(len(TABLE_LIST)),
        format_func=lambda index: TABLE_LIST[index].title_ru,
    )
]

search = ps.text_input(
    "Поиск по текстовым столбцам",
    key=f"q-{spec.name}",
    help="Без учёта регистра. Знаки % и _ ищутся как обычные символы.",
)
page_size = int(
    ps.selectbox(
        "Строк на странице",
        [50, 100, 500, 1000],
        index=2,
        key=f"ps-{spec.name}",
    )
)
prev_key = f"qprev-{spec.name}"
page_key = f"page-{spec.name}"
if st.session_state.get(prev_key) != search:
    st.session_state[prev_key] = search
    st.session_state[page_key] = 1

try:
    total = count_rows(spec, search)
except Exception as exc:
    st.error(public_db_error(exc))
    st.stop()

max_page = max(1, math.ceil(total / page_size)) if total else 1
if page_key not in st.session_state or int(st.session_state[page_key]) > max_page:
    st.session_state[page_key] = min(int(st.session_state.get(page_key, 1) or 1), max_page)
    if int(st.session_state[page_key]) < 1:
        st.session_state[page_key] = 1
page = int(
    ps.number_input("Страница", min_value=1, max_value=max_page, step=1, key=page_key)
)
offset = (page - 1) * page_size

try:
    raw = fetch_table(spec, limit=page_size, offset=offset, search=search)
    fk_maps = {
        column: fetch_fk_options(table)
        for column, table in FOREIGN_KEYS.get(spec.name, {}).items()
    }
except Exception as exc:
    st.error(public_db_error(exc))
    st.stop()

shown_from = 0 if total == 0 or raw.empty else offset + 1
shown_to = offset + len(raw)
st.caption(
    f"Показаны строки {shown_from}–{shown_to} из {total}. "
    "Сохраните изменения до смены страницы, таблицы или поиска."
)
if spec.name == "stations":
    st.caption("Координаты станции — долгота (lon) и широта (lat), WGS84. Пустая пара очищает геометрию.")
if spec.name == "river":
    st.caption("Геометрия реки (wkt) здесь только для чтения. Записать её можно через CSV.")
if spec.name == "measurements":
    st.caption(
        "Время измерения только для чтения. У новой строки его заполнит база датой события, "
        "если не передать measured_at в CSV."
    )

view = _to_editor(spec, raw, fk_maps)
editor_key = f"ed-{spec.name}-{page}-{page_size}-{search}-{st.session_state['rev']}"
edited = ps.data_editor(
    view,
    num_rows="dynamic",
    disabled=spec.readonly,
    column_config=_column_config(spec, fk_maps, view),
    use_container_width=True,
    hide_index=True,
    key=editor_key,
)
st.warning("Удаление строки необратимо; связанные записи могут блокировать удаление.")

csv_bytes = raw.to_csv(index=False, na_rep="").encode("utf-8-sig")
save_col, download_col = st.columns(2)
with save_col:
    save = st.button("Сохранить изменения", type="primary")
with download_col:
    st.download_button(
        "Скачать как CSV",
        data=csv_bytes,
        file_name=f"{spec.name}.csv",
        mime="text/csv",
    )

if save:
    result = apply_changes(spec, raw, edited)
    if result.error:
        st.error(result.error)
    else:
        ps.discard_editor(editor_key)
        st.session_state["flash"] = (
            f"Изменено: {result.updated}, добавлено: {result.inserted}, "
            f"удалено: {result.deleted}."
        )
        st.session_state["rev"] = int(st.session_state["rev"]) + 1
        st.rerun()
