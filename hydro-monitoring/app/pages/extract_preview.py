"""Предпросмотр исходного файла перед сопоставлением полей."""

import streamlit as st
from core import page_state as ps

from core.extract import excel_sheets, extract_file, read_source

st.set_page_config(page_title="Предпросмотр импорта", layout="wide")
ps.init("extract")
st.title("Предпросмотр импорта")
st.caption("Прочитайте исходный файл и проверьте заголовки. Данные в БД не записываются.")
uploaded = ps.file_uploader("Исходный CSV или XLSX", type=["csv", "xlsx"])
if uploaded is None:
    st.stop()

try:
    data = read_source(uploaded)
    sheet = None
    if uploaded.name.lower().endswith(".xlsx"):
        sheet = ps.selectbox("Лист Excel", excel_sheets(data))
    encoding = delimiter = None
    if uploaded.name.lower().endswith(".csv"):
        encoding = ps.selectbox("Кодировка", [None, "utf-8", "utf-8-sig", "cp1251"],
                                format_func=lambda x: x or "Автоматически")
        delimiter = ps.selectbox("Разделитель", [None, ",", ";", "\t"],
                                 format_func=lambda x: {None: "Автоматически", ",": ",", ";": ";", "\t": "Табуляция"}[x])
    header = ps.number_input("Строка заголовков", min_value=1, max_value=1000, value=1, step=1)
    result = extract_file(data, file_name=uploaded.name, sheet=sheet, header_row=int(header),
                          encoding=encoding, delimiter=delimiter)
except Exception as exc:
    st.error(f"Не удалось прочитать файл: {exc}")
    st.stop()

for error in result.errors:
    st.error(error)
if result.errors:
    st.stop()
for warning in result.warnings:
    st.warning(warning)
st.caption(f"Строк данных: {result.row_count}. Столбцов: {len(result.columns)}.")
st.json(result.metadata)
st.dataframe(result.preview(), hide_index=True, use_container_width=True)
