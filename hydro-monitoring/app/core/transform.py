"""Общие средства нормализации и происхождения ячеек для импорта."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import pandas as pd


@dataclass(frozen=True)
class Issue:
    severity: str
    message: str
    row: int | None = None
    column: str | None = None


def clean_text(value: Any) -> str | None:
    if value is None or pd.isna(value):
        return None
    text = unicodedata.normalize("NFC", str(value)).strip()
    return text or None


def parse_date(value: Any) -> date | None:
    if value is None or pd.isna(value):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = clean_text(value)
    if text is None:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError as exc:
        raise ValueError("Некорректная дата.") from exc


def parse_number(value: Any) -> Decimal | None:
    text = clean_text(value)
    if text is None:
        return None
    text = text.replace("\u00a0", " ").replace("\u202f", " ")
    # Пробелы допустимы как разделители групп тысяч.
    if " " in text and not re.fullmatch(r"[+-]?\d{1,3}(?: \d{3})+(?:[.,]\d+)?", text):
        raise ValueError("Некорректная группировка числа.")
    text = text.replace(" ", "").replace(",", ".")
    if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", text):
        raise ValueError("Некорректное число.")
    try:
        number = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError("Некорректное число.") from exc
    if not number.is_finite():
        raise ValueError("Число должно быть конечным.")
    return number
