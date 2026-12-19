"""Графики по значениям таблицы measurements."""

from __future__ import annotations

from datetime import date
from typing import Any

import altair as alt
import pandas as pd
import streamlit as st
from core import page_state as ps

from core.charts import (
    AGGREGATIONS,
    MAX_ROWS,
    PERIODS,
    aggregate_measurements,
    load_date_bounds,
    load_measurements,
    load_parameter_options,
    load_river_options,
    load_station_options,
    pdk_limits,
    prepare_measurements,
    station_summary,
)
from core.db import public_db_error
from core.registry import QA_FLAGS

st.set_page_config(page_title="Графики измерений", layout="wide")
ps.init("charts")

DISPLAY_COLUMNS = {
    "measured_at": "Дата и время",
    "parameter": "Параметр",
    "station": "Станция",
    "river": "Река",
    "value": "Значение",
    "unit": "Единица",
    "qa_flag": "Статус",
}

PDK_COLOR = "#d62728"


def _value_title(unit: str) -> str:
    return f"Значение, {unit}" if unit else "Значение"


def _first_unit(frame: pd.DataFrame) -> str:
    """Единица измерения, если у параметра она одна; иначе подпись без единицы."""
    values = frame["unit"].dropna().astype(str)
    values = values[values.str.strip() != ""].unique()
    return str(values[0]) if len(values) == 1 else ""


def _pdk_value(frame: pd.DataFrame) -> float | None:
    """ПДК рисуем, только если у параметра одно и то же значение во всех строках."""
    values = frame["pdk_limit"].dropna().unique()
    return float(values[0]) if len(values) == 1 else None


def _pdk_rule(pdk: float, *, vertical: bool) -> alt.Chart:
    rule = (
        alt.Chart(pd.DataFrame({"pdk_limit": [pdk]}))
        .mark_rule(color=PDK_COLOR, strokeDash=[6, 4], size=1.5)
    )
    if vertical:
        return rule.encode(x=alt.X("pdk_limit:Q"))
    return rule.encode(y=alt.Y("pdk_limit:Q"))


def _time_chart(
    data: pd.DataFrame, *, aggregated: bool, pdk: float | None, compact: bool = False
) -> Any:
    unit = _first_unit(data)
    tooltips: list[Any] = [
        alt.Tooltip("period:T", title="Дата", format="%d.%m.%Y %H:%M"),
        alt.Tooltip("value:Q", title="Значение", format=".3f"),
        alt.Tooltip("station:N", title="Станция"),
        alt.Tooltip("river:N", title="Река"),
    ]
    if aggregated:
        tooltips.append(alt.Tooltip("n:Q", title="Измерений"))
    else:
        tooltips.append(alt.Tooltip("qa_flag:N", title="Статус"))

    line = (
        alt.Chart(data)
        .mark_line(point=len(data) <= 150)
        .encode(
            x=alt.X("period:T", title="Дата", axis=alt.Axis(format="%d.%m.%Y")),
            y=alt.Y(
                "value:Q", title=_value_title(unit), scale=alt.Scale(zero=False)
            ),
            color=alt.Color("station:N", title="Станция"),
            tooltip=tooltips,
        )
    )
    layers: list[Any] = [line]
    if pdk is not None:
        layers.append(_pdk_rule(pdk, vertical=False))
    return alt.layer(*layers).properties(height=200 if compact else 380).interactive()


def _station_chart(summary: pd.DataFrame, *, pdk: float | None) -> Any:
    unit = _first_unit(summary)
    bars = (
        alt.Chart(summary)
        .mark_bar()
        .encode(
            x=alt.X("value:Q", title=_value_title(unit)),
            y=alt.Y("station:N", title=None, sort="-x"),
            color=alt.Color("station:N", legend=None),
            tooltip=[
                alt.Tooltip("station:N", title="Станция"),
                alt.Tooltip("river:N", title="Река"),
                alt.Tooltip("value:Q", title="Значение", format=".3f"),
                alt.Tooltip("n:Q", title="Измерений"),
                alt.Tooltip("last:T", title="Последнее", format="%d.%m.%Y"),
            ],
        )
    )
    layers: list[Any] = [bars]
    if pdk is not None:
        layers.append(_pdk_rule(pdk, vertical=True))
    return (
        alt.layer(*layers)
        .properties(height=max(220, 38 * len(summary)))
        .interactive()
    )


def _parameter_heading(parameter: str, unit: str) -> str:
    return f"{parameter} ({unit})" if unit else parameter


def _parameter_options(parameters: pd.DataFrame) -> tuple[dict[int, str], list[int]]:
    labels: dict[int, str] = {}
    with_data: list[int] = []
    for row in parameters.itertuples(index=False):
        unit = row.unit if isinstance(row.unit, str) and row.unit else ""
        suffix = "" if row.has_data else " — нет данных"
        labels[int(row.id)] = f"{row.name}{f' ({unit})' if unit else ''}{suffix}"
        if row.has_data:
            with_data.append(int(row.id))
    return labels, with_data[:1]


st.title("Графики измерений")
st.caption(
    "Значения из measurements по времени и по станциям. "
    "Каждый график показывает один параметр, чтобы не смешивать разные единицы измерения."
)

try:
    parameters = load_parameter_options()
    rivers = load_river_options()
    stations = load_station_options()
    bounds = load_date_bounds()
except Exception as exc:
    st.error(public_db_error(exc))
    st.stop()

if parameters.empty:
    st.info("Справочник parameters пуст: сначала заполните его и загрузите измерения.")
    st.stop()
if bounds is None:
    st.info("В таблице measurements пока нет строк: загрузите измерения на странице «Загрузка CSV».")
    st.stop()

parameter_labels, default_parameters = _parameter_options(parameters)
if not default_parameters:
    default_parameters = [next(iter(parameter_labels))]

with st.container(border=True):
    first, second = st.columns(2)
    with first:
        selected_parameter = ps.selectbox(
            "Параметры",
            container=first,
            options=[0, *parameter_labels],
            format_func=lambda value: "Все" if value == 0 else parameter_labels[value],
            help="Выберите один показатель или покажите все показатели.",
        )
    with second:
        river_labels = {
            int(row.id): str(row.name) for row in rivers.itertuples(index=False)
        }
        selected_rivers = ps.multiselect(
            "Реки",
            container=second,
            options=list(river_labels),
            format_func=river_labels.get,
            help="Пусто — все реки.",
        )

    if selected_rivers:
        stations = stations[stations["river_id"].isin(selected_rivers)]
    station_labels = {
        int(row.id): f"{row.name} ({row.river})" if row.river else str(row.name)
        for row in stations.itertuples(index=False)
    }
    third, fourth = st.columns(2)
    with third:
        station_choice = ps.multiselect(
            "Станции",
            container=third,
            options=[0, *station_labels],
            format_func=lambda value: "Все" if value == 0 else station_labels[value],
            key="chart-stations-" + "-".join(str(value) for value in selected_rivers),
            placeholder="Все",
            help="Пусто или «Все» — все станции выбранных рек.",
        )
    with fourth:
        selected_flags = ps.multiselect(
            "Статус проверки",
            container=fourth,
            options=list(QA_FLAGS),
            default=list(QA_FLAGS),
        )

    fifth, sixth, seventh = st.columns(3)
    with fifth:
        date_range = ps.date_input(
            "Период измерений",
            container=fifth,
            value=bounds,
            min_value=bounds[0],
            max_value=bounds[1],
        )
    with sixth:
        period_label = ps.selectbox("Интервал усреднения", list(PERIODS), container=sixth)
    with seventh:
        agg_label = ps.selectbox(
            "Агрегация",
            list(AGGREGATIONS),
            container=seventh,
            help="Используется в сводке по станциям и при усреднении по интервалу.",
        )

if isinstance(date_range, (tuple, list)):
    date_from: date = date_range[0]
    date_to: date = date_range[1] if len(date_range) > 1 else bounds[1]
else:
    date_from = date_to = date_range
if date_from > date_to:
    date_from, date_to = date_to, date_from

selected_parameters = list(parameter_labels) if selected_parameter == 0 else [selected_parameter]
selected_stations = [] if 0 in station_choice else station_choice
if not selected_flags:
    st.warning("Выберите хотя бы один статус проверки.")
    st.stop()

try:
    with st.spinner("Читаю измерения…"):
        raw = load_measurements(
            selected_parameters,
            river_ids=selected_rivers,
            station_ids=selected_stations,
            date_from=date_from,
            date_to=date_to,
            qa_flags=selected_flags,
        )
except Exception as exc:
    st.error(public_db_error(exc))
    st.stop()

frame = prepare_measurements(raw)
if frame.empty:
    st.warning("По выбранным фильтрам измерений нет.")
    st.stop()
if len(raw) >= MAX_ROWS:
    st.warning(
        f"Показаны первые {MAX_ROWS} строк. Сузьте период или фильтры, "
        "чтобы увидеть остальные измерения."
    )

period_text = (
    f"{frame['measured_at'].min():%d.%m.%Y} — {frame['measured_at'].max():%d.%m.%Y}"
)
metric_row = st.columns(4)
metric_row[0].metric("Измерений", f"{len(frame):,}".replace(",", " "))
metric_row[1].metric("Параметров", frame["parameter"].nunique())
metric_row[2].metric("Станций", frame["station"].nunique())
metric_row[3].metric("Период", period_text)

active_tab = ps.radio("Раздел графиков", ["Динамика", "По станциям", "Данные"], horizontal=True,
                      label_visibility="collapsed")

aggfunc = AGGREGATIONS[agg_label]
period = PERIODS[period_label]

if active_tab == "Динамика":
    if period is None:
        st.caption(
            "Точки — отдельные измерения. Выберите интервал усреднения, "
            "чтобы сгладить ряд по дням, неделям или месяцам."
        )
    else:
        st.caption(
            f"Значения объединены по интервалу «{period_label}», "
            f"агрегация — {agg_label.lower()}."
        )
    for parameter, sub in frame.groupby("parameter", sort=True):
        unit = _first_unit(sub)
        st.subheader(_parameter_heading(parameter, unit))
        if sub["station"].nunique() > 12:
            st.caption(
                f"На графике {sub['station'].nunique()} станций. "
                "Выберите реку или конкретные станции, чтобы разобрать линии."
            )
        pdk = _pdk_value(sub)
        if period is None:
            plot = sub.assign(period=sub["measured_at"])
            chart = _time_chart(plot, aggregated=False, pdk=pdk)
        else:
            plot = aggregate_measurements(sub, period, aggfunc)
            chart = _time_chart(plot, aggregated=True, pdk=pdk)
        st.altair_chart(chart, use_container_width=True)
        if pdk is not None:
            st.caption(f"Пунктир — ПДК {pdk:g} {unit}".rstrip() + ".")

    if selected_parameter != 0:
        heading, sorting = st.columns([3, 1])
        heading.subheader("Другие показатели")
        order = ps.selectbox(
            "Сортировка других показателей",
            ["По названию", "По минимуму", "По максимуму"],
            container=sorting,
        )
        st.caption("У каждого графика своя шкала. Фильтры станций и периода сохраняются.")
        other_ids = [key for key in parameter_labels if key != selected_parameter]
        try:
            other_raw = load_measurements(
                other_ids, river_ids=selected_rivers, station_ids=selected_stations,
                date_from=date_from, date_to=date_to, qa_flags=selected_flags,
            ) if other_ids else pd.DataFrame()
            others = prepare_measurements(other_raw)
        except Exception as exc:
            st.error(public_db_error(exc))
            others = pd.DataFrame()
        if len(other_raw) >= MAX_ROWS:
            st.warning(f"Для других показателей показаны первые {MAX_ROWS} измерений. Сузьте период или выберите станции.")
        if others.empty:
            st.info("Других показателей по выбранным фильтрам нет.")
        else:
            groups = list(others.groupby("parameter", sort=True))
            if order != "По названию":
                stat = "min" if order == "По минимуму" else "max"
                groups.sort(key=lambda item: getattr(item[1]["value"], stat)())
            cards = st.columns(3)
            for index, (parameter, sub) in enumerate(groups):
                with cards[index % 3].container(border=True):
                    unit = _first_unit(sub)
                    st.markdown(f"**{_parameter_heading(parameter, unit)}**")
                    st.caption(f"Мин. {sub['value'].min():g} · Макс. {sub['value'].max():g}")
                    if period is None:
                        plot = sub.assign(period=sub["measured_at"])
                    else:
                        plot = aggregate_measurements(sub, period, aggfunc)
                    st.altair_chart(
                        _time_chart(plot, aggregated=period is not None, pdk=None, compact=True),
                        use_container_width=True,
                    )

if active_tab == "По станциям":
    st.caption(
        f"{agg_label} по каждой станции за выбранный период; "
        "n в подсказке — число измерений."
    )
    station_limit = ps.selectbox(
        "Станций на графике",
        [10, 20, 30, 50, 100, 0],
        index=1,
        format_func=lambda value: "Все" if value == 0 else str(value),
        help="Станции сортируются по значению агрегации по убыванию.",
    )
    for parameter, sub in frame.groupby("parameter", sort=True):
        unit = _first_unit(sub)
        st.subheader(_parameter_heading(parameter, unit))
        summary = station_summary(sub, aggfunc)
        if summary.empty:
            st.caption("Нет данных для сводки.")
            continue
        total_stations = len(summary)
        if station_limit:
            summary = summary.head(station_limit)
        pdk = _pdk_value(sub)
        st.altair_chart(_station_chart(summary, pdk=pdk), use_container_width=True)
        if total_stations > len(summary):
            st.caption(f"Показаны {len(summary)} из {total_stations} станций.")
        if pdk is not None:
            st.caption(f"Пунктир — ПДК {pdk:g} {unit}".rstrip() + ".")

if active_tab == "Данные":
    display = frame[list(DISPLAY_COLUMNS)].rename(columns=DISPLAY_COLUMNS)
    st.caption(f"Строк: {len(display)}. Скачивается та же выборка, что и на графиках.")
    st.dataframe(display, hide_index=True, use_container_width=True)
    st.download_button(
        "Скачать данные CSV",
        data=display.to_csv(index=False, na_rep="").encode("utf-8-sig"),
        file_name="measurements_chart.csv",
        mime="text/csv",
    )
    limits = pdk_limits(frame)
    if not limits.empty:
        st.markdown("**ПДК по выбранным параметрам**")
        st.dataframe(
            limits.rename(
                columns={
                    "parameter": "Параметр",
                    "unit": "Единица",
                    "pdk_limit": "ПДК",
                }
            ),
            hide_index=True,
            use_container_width=True,
        )
        st.caption("На графиках ПДК показана красным пунктиром.")
