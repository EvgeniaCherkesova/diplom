"""Сохранение состояния страниц между переходами и обновлениями браузера."""

from __future__ import annotations

import io
import json
import os
import secrets
import sqlite3
from contextlib import closing
from functools import lru_cache
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

_TOKEN = "_persistent_token"
_PAGE = "_persistent_page"


@lru_cache(maxsize=4)
def _prepare(directory: str) -> Path:
    path = Path(directory)
    path.mkdir(parents=True, exist_ok=True)
    database = path / "state.sqlite3"
    with closing(sqlite3.connect(database, timeout=15)) as conn, conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE IF NOT EXISTS state (token TEXT, key TEXT, value BLOB, PRIMARY KEY(token,key))")
    return database


def _database() -> sqlite3.Connection:
    directory = Path(os.environ.get("HYDRO_STATE_DIR", ".page_state"))
    return sqlite3.connect(_prepare(str(directory)), timeout=15)


def _get(token: str, key: str) -> bytes | None:
    with closing(_database()) as conn:
        row = conn.execute("SELECT value FROM state WHERE token=? AND key=?", (token, key)).fetchone()
    return row[0] if row else None


def _put(token: str, key: str, value: bytes) -> None:
    with closing(_database()) as conn, conn:
        conn.execute("INSERT INTO state VALUES (?,?,?) ON CONFLICT(token,key) DO UPDATE SET value=excluded.value",
                     (token, key, value))


def _delete(token: str, key: str) -> None:
    with closing(_database()) as conn, conn:
        conn.execute("DELETE FROM state WHERE token=? AND key=?", (token, key))


def _encode(value: Any) -> bytes:
    def default(item: Any) -> Any:
        if isinstance(item, (datetime, date)):
            return {"__date__": item.isoformat(), "datetime": isinstance(item, datetime)}
        raise TypeError(f"Неподдерживаемое значение {type(item).__name__}")
    return json.dumps(value, default=default, ensure_ascii=False).encode("utf-8")


def _decode(value: bytes) -> Any:
    def hook(item: dict) -> Any:
        if "__date__" in item:
            return (datetime if item.get("datetime") else date).fromisoformat(item["__date__"])
        return item
    return json.loads(value, object_hook=hook)


def init(page: str) -> None:
    """Вызывать в начале каждой страницы после set_page_config."""
    token = st.session_state.get(_TOKEN) or st.query_params.get("session")
    if not isinstance(token, str) or len(token) != 43 or not all(c.isalnum() or c in "-_" for c in token):
        token = secrets.token_urlsafe(32)
    st.session_state[_TOKEN] = token
    st.session_state[_PAGE] = page
    if st.query_params.get("session") != token:
        st.query_params["session"] = token


def _key(name: str) -> str:
    return f"{st.session_state[_PAGE]}:{name}"


def mark_transformed(signature: str) -> None:
    _put(st.session_state[_TOKEN], _key("transformed"), signature.encode())


def is_transformed(signature: str) -> bool:
    return _get(st.session_state[_TOKEN], _key("transformed")) == signature.encode()


def _widget_key(name: str) -> str:
    return "persist-" + sha256(_key(name).encode()).hexdigest()


def _widget(method, label: str, *args, **kwargs):
    container = kwargs.pop("container", None)
    if container is not None:
        method = getattr(container, method.__name__)
    name = str(kwargs.pop("key", label))
    token = st.session_state[_TOKEN]
    storage_key, widget_key = _key(name), _widget_key(name)
    if widget_key not in st.session_state:
        saved = _get(token, storage_key)
        if saved is not None:
            value = _decode(saved)
            options = args[0] if args and method.__name__ in ("selectbox", "multiselect", "radio") else kwargs.get("options")
            if options is not None and method.__name__ in ("selectbox", "multiselect", "radio"):
                if method.__name__ == "multiselect":
                    value = [item for item in value if item in options]
                elif value not in options:
                    value = None
            if value is not None:
                st.session_state[widget_key] = value
    def changed():
        _put(token, storage_key, _encode(st.session_state[widget_key]))
    value = method(label, *args, key=widget_key, on_change=changed, **kwargs)
    _put(token, storage_key, _encode(value))
    return value


def selectbox(label, *args, **kwargs):
    return _widget(st.selectbox, label, *args, **kwargs)


def multiselect(label, *args, **kwargs):
    return _widget(st.multiselect, label, *args, **kwargs)


def text_input(label, *args, **kwargs):
    return _widget(st.text_input, label, *args, **kwargs)


def number_input(label, *args, **kwargs):
    return _widget(st.number_input, label, *args, **kwargs)


def date_input(label, *args, **kwargs):
    value = _widget(st.date_input, label, *args, **kwargs)
    return tuple(value) if isinstance(value, list) else value


def checkbox(label, *args, **kwargs):
    return _widget(st.checkbox, label, *args, **kwargs)


def radio(label, *args, **kwargs):
    return _widget(st.radio, label, *args, **kwargs)


class SavedUpload(io.BytesIO):
    def __init__(self, data: bytes, name: str):
        super().__init__(data)
        self.name = name


def file_uploader(label, *args, **kwargs):
    name = str(kwargs.pop("key", label))
    token = st.session_state[_TOKEN]
    storage_key = _key(name)
    generation = _get(token, storage_key + ":generation") or b"0"
    widget_key = _widget_key(name) + "-" + generation.decode()

    def changed():
        upload = st.session_state.get(widget_key)
        if upload is None:
            _delete(token, storage_key)
        else:
            header = json.dumps(upload.name, ensure_ascii=False).encode("utf-8")
            _put(token, storage_key, len(header).to_bytes(4, "big") + header + upload.getvalue())

    upload = st.file_uploader(label, *args, key=widget_key, on_change=changed, **kwargs)
    saved = _get(token, storage_key)
    if upload is not None or saved is None:
        return upload
    size = int.from_bytes(saved[:4], "big")
    filename = json.loads(saved[4:4 + size])
    st.caption(f"Восстановлен файл {filename}.")
    if st.button("Удалить сохранённый файл", key=widget_key + "-clear"):
        _delete(token, storage_key)
        _put(token, storage_key + ":generation", str(int(generation) + 1).encode())
        st.rerun()
    return SavedUpload(saved[4 + size:], filename)


def data_editor(frame: pd.DataFrame, *args, **kwargs) -> pd.DataFrame:
    """Восстановить черновик при повторном открытии редактора."""
    name = str(kwargs.pop("key", "editor"))
    token = st.session_state[_TOKEN]
    storage_key = _key(name)
    base_key = _widget_key(name) + "-base"
    if base_key not in st.session_state or _widget_key(name) not in st.session_state:
        saved = _get(token, storage_key)
        base = pd.read_json(io.StringIO(saved.decode()), orient="table") if saved else frame
        st.session_state[base_key] = base
    edited = st.data_editor(st.session_state[base_key], *args, key=_widget_key(name), **kwargs)
    _put(token, storage_key, edited.to_json(orient="table", date_format="iso", index=False).encode())
    return edited


def discard_editor(name: str) -> None:
    token = st.session_state[_TOKEN]
    _delete(token, _key(name))
    st.session_state.pop(_widget_key(name) + "-base", None)
