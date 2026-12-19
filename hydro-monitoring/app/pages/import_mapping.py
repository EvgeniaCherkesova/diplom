"""Сопоставление исходных данных измерений перед преобразованием."""

import hashlib

import streamlit as st
from core import page_state as ps

from core.db import get_engine, public_db_error
from core.import_events import event_candidates
from core.import_load import load_import
from core.import_schema import check_import_schema
from core.extract import excel_sheets, extract_file, read_source
from core.mapping import (
    COMMON_FIELDS, FIELDS, LONG_FIELDS, MappingTemplate, suggest_dictionary, suggest_fields,
)
from core.mapping_catalogs import load_mapping_catalogs
from core.physchem import transform_physchem
from core.validation import validate_physchem
from core.validation_refs import load_reference_snapshot

st.set_page_config(page_title="Сопоставление импорта", layout="wide")
ps.init("import_mapping")
st.title("Сопоставление импорта")
st.caption("Настройте соответствия для измерений. Запись в основные таблицы не выполняется.")
uploaded = ps.file_uploader("Исходный CSV или XLSX", type=["csv", "xlsx"])
template_file = ps.file_uploader("Шаблон сопоставления JSON (необязательно)", type=["json"])
if uploaded is None:
    st.stop()

template = None
try:
    if template_file is not None:
        template = MappingTemplate.from_json(template_file.getvalue())
    data = read_source(uploaded)
    sheet = None
    if uploaded.name.lower().endswith(".xlsx"):
        sheet = ps.selectbox("Лист Excel", excel_sheets(data))
    header = ps.number_input("Строка заголовков", min_value=1, max_value=1000, value=1)
    extracted = extract_file(data, file_name=uploaded.name, sheet=sheet, header_row=int(header))
    if extracted.errors:
        raise ValueError("; ".join(extracted.errors))
    frame = extracted.frame
except Exception as exc:
    st.error(f"Не удалось прочитать файл или шаблон: {exc}")
    st.stop()

st.dataframe(frame.head(50), hide_index=True, use_container_width=True)
layouts = {"Длинный (показатель и значение)": "long", "Широкий (столбцы показателей)": "wide"}
layout_label = ps.selectbox("Структура файла", list(layouts), index=1 if template and template.layout == "wide" else 0)
layout = layouts[layout_label]
fields = LONG_FIELDS if layout == "long" else (*COMMON_FIELDS, "unit", "method")
columns = list(frame.columns)
suggestions = suggest_fields(columns, fields)
mapping = {}
for field in fields:
    suggestion = suggestions[field]
    preferred = template.fields.get(field) if template and template.layout == layout else suggestion.source
    options = [None, *columns]
    index = options.index(preferred) if preferred in options else 0
    label = FIELDS[field] + (" *" if field in ("station", "event_date", "parameter", "value") else "")
    if suggestion.candidates:
        st.caption(f"{label} — варианты для проверки: {', '.join(suggestion.candidates)}")
    selected = ps.selectbox(
        label, options, index=index, format_func=lambda value: "Не сопоставлено" if value is None else value,
        key=f"map-{uploaded.name}-{sheet}-{header}-{layout}-{field}-{preferred}",
    )
    if selected is not None:
        mapping[field] = selected

measures = {}
if layout == "wide":
    available = [column for column in columns if column not in mapping.values()]
    defaults = [column for column in available if template and column in template.measures]
    selected = ps.multiselect("Столбцы показателей", available, default=defaults)
    for column in selected:
        name = ps.text_input(
            f"Название показателя для «{column}»",
            value=template.measures.get(column, column) if template else column,
            key=f"measure-{uploaded.name}-{column}",
        )
        measures[column] = name

defaults = {}
with st.expander("Общие значения для файла"):
    st.caption("Используются для полей без столбца или с пустой ячейкой.")
    for field in (*COMMON_FIELDS, "unit", "method"):
        value = ps.text_input(FIELDS[field], value=template.defaults.get(field, "") if template else "",
                              key=f"default-{uploaded.name}-{field}")
        if value.strip():
            defaults[field] = value.strip()

resolutions = {}
try:
    catalogs = load_mapping_catalogs()
except Exception as exc:
    st.warning(f"Справочники недоступны: {public_db_error(exc)}")
    catalogs = {}

for field in ("river", "station", "parameter", "unit", "method", "source", "person"):
    if field not in catalogs:
        continue
    if field == "parameter" and layout == "wide":
        values = sorted(set(measures.values()))
    elif field in mapping:
        values = sorted({str(value).strip() for value in frame[mapping[field]].dropna() if str(value).strip()})
    else:
        values = []
    if field in defaults:
        values = sorted(set(values) | {defaults[field]})
    if not values:
        continue
    with st.expander(f"Справочник «{FIELDS[field]}» ({len(values)})"):
        if len(values) > 200:
            st.warning("Больше 200 уникальных значений. Разделите файл для ручного сопоставления.")
            continue
        resolved = {}
        names = list(dict.fromkeys(catalogs[field]))
        for value in values:
            suggestion = suggest_dictionary(value, names)
            saved = template.resolutions.get(field, {}).get(value) if template else None
            preferred = saved if saved in names else suggestion.source
            options = [None, *names]
            if suggestion.candidates:
                st.caption(f"{value} — варианты: {', '.join(suggestion.candidates)}")
            choice = ps.selectbox(
                value, options, index=options.index(preferred) if preferred in options else 0,
                format_func=lambda item: "Не сопоставлено" if item is None else item,
                key=f"dict-{uploaded.name}-{field}-{value}-{preferred}",
            )
            if choice is not None:
                resolved[value] = choice
        resolutions[field] = resolved

result = MappingTemplate(layout, mapping, measures, resolutions, defaults)
errors = result.validate(columns)
if errors:
    for error in errors:
        st.error(error)
else:
    st.success("Структура сопоставления заполнена.")
st.download_button(
    "Скачать шаблон JSON", result.to_json().encode("utf-8"),
    file_name="mapping.json", mime="application/json", disabled=bool(errors),
)
st.caption("Несопоставленные значения справочников требуют проверки перед будущей загрузкой.")
signature = hashlib.sha256(data + result.to_json().encode() + str((sheet, header)).encode()).hexdigest()
if not errors and st.button("Преобразовать и показать результат", type="primary"):
    transformed = transform_physchem(frame, result, extracted.metadata.get("source_rows"))
    st.session_state["validated_import"] = (signature, transformed)
    ps.mark_transformed(signature)
if ps.is_transformed(signature) and "validated_import" not in st.session_state:
    st.session_state["validated_import"] = (signature, transform_physchem(frame, result, extracted.metadata.get("source_rows")))
if not errors and st.session_state.get("validated_import", (None,))[0] == signature:
    transformed = st.session_state["validated_import"][1]
    st.subheader("События отбора")
    st.dataframe(transformed.events, hide_index=True, use_container_width=True)
    st.subheader("Измерения")
    st.dataframe(transformed.measurements, hide_index=True, use_container_width=True)
    dates = transformed.events["event_date"].dropna() if "event_date" in transformed.events else []
    references = None
    try:
        if len(dates):
            references = load_reference_snapshot(min(dates), max(dates))
    except Exception as exc:
        st.error(f"Ссылочная проверка недоступна: {public_db_error(exc)}")
    report = validate_physchem(transformed, references=references, original=frame,
                               source_rows=extracted.metadata.get("source_rows"), field_mapping=mapping)
    st.subheader("Отчёт проверки")
    st.write(f"Корректных измерений {report.valid_records} из {report.record_count}. "
             f"Ошибок {report.errors}, предупреждений {report.warnings}.")
    st.dataframe(report.report_frame(), hide_index=True, use_container_width=True)
    st.download_button("Скачать отчёт CSV", report.csv_bytes(), file_name="validation_report.csv", mime="text/csv")
    confirmed = ps.checkbox("Я проверил предупреждения") if report.warnings else False
    if report.errors or references is None:
        st.error("Проверка не пройдена. Импорт заблокирован.")
    elif report.can_import(confirmed):
        st.success("Проверка пройдена. Данные готовы к следующему этапу загрузки.")
        try:
            engine = get_engine()
            schema_errors = check_import_schema(engine)
            if schema_errors:
                st.warning("Для загрузки требуется миграция 001_import_history.sql и совместимая схема.")
                for message in schema_errors:
                    st.caption(message)
                st.stop()
            candidates = event_candidates(engine, transformed.events)
        except Exception as exc:
            st.error(f"Не удалось проверить схему загрузки: {public_db_error(exc)}")
            st.stop()
        st.subheader("Выбор событий отбора")
        st.caption("Для каждой группы выберите новое событие или явно укажите существующее.")
        choices = {}
        for event in transformed.events.itertuples(index=False):
            options = dict(candidates[event.event_ref])
            choices[event.event_ref] = ps.selectbox(
                f"{event.event_ref} · {event.station} · {event.event_date}",
                ["unselected", None, *options],
                format_func=lambda x, labels=options: "Выберите действие" if x == "unselected" else ("Создать событие" if x is None else labels[x]),
                key=f"event-choice-{signature}-{event.event_ref}",
            )
        ready = all(value != "unselected" for value in choices.values())
        confirm_similar = ps.checkbox(
            "Подтверждаю, что похожие измерения в других событиях относятся к разным пробам",
            key=f"similar-{signature}",
        )
        consent = ps.checkbox("Подтверждаю запись проверенных данных в PostgreSQL", key=f"load-consent-{signature}")
        if st.button("Загрузить в PostgreSQL", disabled=not (ready and consent), type="primary"):
            try:
                loaded = load_import(engine, transformed, report, file_data=data, file_name=uploaded.name,
                                     mapping=result, settings={"sheet": sheet, "header_row": int(header),
                                                              "confirm_similar_measurements": confirm_similar},
                                     event_choices=choices, warnings_confirmed=confirmed)
            except Exception as exc:
                st.error(f"Загрузка не выполнена: {public_db_error(exc)}")
            else:
                st.success(f"Импорт №{loaded.batch_id} завершён. Новых событий {loaded.events}, измерений {loaded.measurements}.")
