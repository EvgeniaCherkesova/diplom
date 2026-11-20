"""Подключение к PostgreSQL из переменных окружения."""

from __future__ import annotations

import os
import re
from functools import lru_cache

import streamlit as st
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from urllib.parse import quote_plus

_ENV_KEYS = (
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_DB",
    "POSTGRES_HOST",
    "POSTGRES_PORT",
)


def public_db_error(exc: Exception) -> str:
    """Текст ошибки без пароля из URL подключения."""
    message = str(exc)
    password = os.environ.get("POSTGRES_PASSWORD")
    if password:
        message = message.replace(password, "***")
    return re.sub(r"://([^:/@]+):([^@]+)@", r"://\1:***@", message)


def build_engine() -> Engine:
    missing = [key for key in _ENV_KEYS if not os.getenv(key)]
    if missing:
        raise RuntimeError(
            "Не заданы переменные окружения: " + ", ".join(missing)
        )
    user = quote_plus(os.environ["POSTGRES_USER"])
    password = quote_plus(os.environ["POSTGRES_PASSWORD"])
    host = os.environ["POSTGRES_HOST"]
    port = os.environ["POSTGRES_PORT"]
    database = quote_plus(os.environ["POSTGRES_DB"])
    url = f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{database}"
    return create_engine(url, pool_pre_ping=True)


@lru_cache(maxsize=1)
def _process_engine() -> Engine:
    """Запасной кэш, если код вызывают вне сессии Streamlit (тесты, скрипты)."""
    return build_engine()


@st.cache_resource
def get_engine() -> Engine:
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx

        if get_script_run_ctx() is None:
            return _process_engine()
    except Exception:
        return _process_engine()
    return build_engine()
