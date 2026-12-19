"""Главная страница: состояние базы и переход к загрузке и правке."""

from __future__ import annotations

import pandas as pd
import streamlit as st
from core import page_state as ps
from sqlalchemy import text

from core.crud import count_rows
from core.db import get_engine, public_db_error
from core.registry import TABLE_LIST

st.set_page_config(page_title="Гидромониторинг", layout="wide")
ps.init("home")
st.title("Система данных гидроэкологического мониторинга рек")
st.write(
    "Минимальный каркас: загрузка CSV в таблицы PostgreSQL/PostGIS/TimescaleDB, "
    "просмотр и правка записей. Страницы открываются в боковом меню."
)

try:
    with get_engine().connect() as connection:
        connection.execute(text("SELECT 1"))
except Exception as exc:
    st.markdown("❌ Нет подключения к базе данных.")
    st.error(public_db_error(exc))
else:
    st.markdown("✅ Подключение к базе данных установлено.")
    summary = pd.DataFrame(
        [
            {
                "Таблица": spec.title_ru,
                "Имя в БД": spec.name,
                "Строк": count_rows(spec),
            }
            for spec in TABLE_LIST
        ]
    )
    st.dataframe(summary, hide_index=True, use_container_width=True)
    st.caption(
        "Справочники ролей, единиц, методов, параметров и таксонов уже заполнены "
        "при первом запуске базы. Остальные таблицы загружаются CSV в порядке, "
        "указанном в README."
    )
