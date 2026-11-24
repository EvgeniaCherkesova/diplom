"""Чтение, проверка и загрузка CSV. Имена столбцов берутся только из реестра."""

from __future__ import annotations

import io
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy.exc import SQLAlchemyError

from core.registry import QA_FLAGS, TableSpec, column_type

_DATE_FORMATS = ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y")
MAX_CSV_BYTES = 10 * 1024 * 1024
MAX_CSV_ROWS = 50_000


def read_csv(file: Any) -> pd.DataFrame:
    """Прочитать CSV: кодировка UTF-8 (с BOM) или CP1251, разделитель запятая или точка с запятой."""
    raw = _read_bytes(file)
    if len(raw) > MAX_CSV_BYTES:
        raise ValueError(f"Файл превышает допустимый размер {MAX_CSV_BYTES // (1024 * 1024)} МиБ.")
    if not raw.strip():
        raise ValueError("Файл пуст.")
    text = _decode(raw)
    if not text.strip():
        raise ValueError("Файл пуст.")
    header = text.splitlines()[0]
    delimiter = ";" if header.count(";") > header.count(",") else ","
    frame = pd.read_csv(
        io.StringIO(text),
        sep=delimiter,
        dtype=str,
        keep_default_na=False,
        skipinitialspace=True,
    )
    if len(frame) > MAX_CSV_ROWS:
        raise ValueError(f"В файле больше {MAX_CSV_ROWS} строк. Разбейте его на несколько файлов.")
    frame.columns = [str(column).strip() for column in frame.columns]
    if len(frame.columns) != len(set(frame.columns)):
        raise ValueError("В заголовке CSV повторяются имена столбцов.")
    return frame


def validate(spec: TableSpec, df: pd.DataFrame) -> list[str]:
    """Проверить таблицу и привести типы на месте. Пустой список — файл можно загружать."""
    errors: list[str] = []
    allowed = list(spec.columns)
    unknown = [column for column in df.columns if column not in allowed]
    missing = [column for column in spec.required if column not in df.columns]
    if unknown:
        errors.append(
            "Неизвестные столбцы: "
            + ", ".join(unknown)
            + ". Допустимые: "
            + ", ".join(allowed)
            + "."
        )
    if missing:
        errors.append(
            "Отсутствуют обязательные столбцы: " + ", ".join(missing) + "."
        )

    # measured_at определяется событием и может быть пропущен в CSV.
    # Если столбец присутствует, пустые значения также оставляем на автозаполнение БД.
    if spec.name == "measurements" and "measured_at" not in df.columns:
        df["measured_at"] = None

    present = [column for column in spec.columns if column in df.columns]
    seen_ids: dict[int, int] = {}
    for position, (_, row) in enumerate(df.iterrows()):
        line_no = position + 2
        for column in present:
            raw = _cell_text(row[column])
            if column in spec.required and raw is None:
                errors.append(
                    f"Строка {line_no}: пустое значение в обязательном столбце «{column}»."
                )
                df.at[row.name, column] = None
                continue
            if raw is None:
                df.at[row.name, column] = None
                continue
            parsed, error = _parse_cell(column, raw, line_no)
            if error:
                errors.append(error)
                continue
            df.at[row.name, column] = parsed
            if column == "id" and isinstance(parsed, int):
                if parsed in seen_ids:
                    errors.append(
                        f"Строка {line_no}: повторяющийся id {parsed} "
                        f"(уже был в строке {seen_ids[parsed]})."
                    )
                else:
                    seen_ids[parsed] = line_no
        errors.extend(_lon_lat_errors(df, row, line_no))
    return errors


def load(spec: TableSpec, df: pd.DataFrame) -> int:
    """Вставить строки одной транзакцией. При ошибке база не меняется."""
    from core.crud import humanize_db_error, insert_dataframe
    from core.db import get_engine

    if spec.name not in {item.name for item in _tables()}:
        raise RuntimeError(f"Неизвестная таблица: {spec.name}")
    try:
        with get_engine().begin() as conn:
            return insert_dataframe(conn, spec, df)
    except SQLAlchemyError as exc:
        raise RuntimeError(humanize_db_error(exc)) from exc


def _tables():
    from core.registry import TABLE_LIST

    return TABLE_LIST


def _read_bytes(file: Any) -> bytes:
    if isinstance(file, (bytes, bytearray)):
        return bytes(file)
    if isinstance(file, str):
        return Path(file).read_bytes()
    if isinstance(file, Path):
        return file.read_bytes()
    # Streamlit отдаёт тот же буфер на каждом перезапуске страницы.
    # Без перевода в начало повторное чтение (кнопка «Загрузить») видит пустой файл.
    if hasattr(file, "seek"):
        try:
            file.seek(0)
        except (OSError, AttributeError, io.UnsupportedOperation):
            pass
    data = file.read()
    if isinstance(data, str):
        return data.encode("utf-8")
    return bytes(data)


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            return raw.decode("cp1251")
        except UnicodeDecodeError as exc:
            raise ValueError(
                "Не удалось декодировать файл (ожидается UTF-8 или CP1251)."
            ) from exc


def _cell_text(value: Any) -> str | None:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except TypeError:
        pass
    text = str(value).strip()
    return text or None


def _parse_cell(column: str, raw: str, line_no: int) -> tuple[Any, str | None]:
    kind = column_type(column)
    if column == "qa_flag":
        if raw not in QA_FLAGS:
            allowed = ", ".join(QA_FLAGS)
            return None, (
                f"Строка {line_no}: недопустимое значение qa_flag «{raw}». "
                f"Допустимо: {allowed}."
            )
        return raw, None
    if kind == "int":
        number, error = _parse_number(raw, line_no, column)
        if error:
            return None, error
        if number is None or float(number) != int(number):
            return None, (
                f"Строка {line_no}: значение «{raw}» в столбце «{column}» "
                "должно быть целым числом."
            )
        return int(number), None
    if kind == "float":
        number, error = _parse_number(raw, line_no, column)
        if error:
            return None, error
        if column == "lon" and number is not None and not -180 <= number <= 180:
            return None, (
                f"Строка {line_no}: долгота lon={number} вне диапазона [-180, 180]."
            )
        if column == "lat" and number is not None and not -90 <= number <= 90:
            return None, (
                f"Строка {line_no}: широта lat={number} вне диапазона [-90, 90]."
            )
        return number, None
    if kind == "date":
        parsed = _parse_date(raw)
        if parsed is None:
            return None, (
                f"Строка {line_no}: дата «{raw}» в столбце «{column}» не распознана. "
                "Ожидается ГГГГ-ММ-ДД."
            )
        return parsed, None
    if kind == "timestamptz":
        parsed = _parse_timestamp(raw)
        if parsed is None:
            return None, (
                f"Строка {line_no}: момент времени «{raw}» в столбце «{column}» "
                "не распознан. Ожидается ISO, например 2024-06-12T08:00:00+07:00."
            )
        return parsed, None
    return raw, None


def _parse_number(raw: str, line_no: int, column: str) -> tuple[float | None, str | None]:
    text = raw.strip().replace(" ", "").replace("\u00a0", "")
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        number = float(text)
    except ValueError:
        return None, (
            f"Строка {line_no}: значение «{raw}» в столбце «{column}» не является числом."
        )
    if number != number or number in (float("inf"), float("-inf")):
        return None, (
            f"Строка {line_no}: значение «{raw}» в столбце «{column}» не является числом."
        )
    return number, None


def _parse_date(raw: str) -> date | None:
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def _parse_timestamp(raw: str) -> datetime | None:
    text = raw.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        parsed = _parse_date(text)
        if parsed is None:
            return None
        return datetime(parsed.year, parsed.month, parsed.day)


def _lon_lat_errors(df: pd.DataFrame, row: pd.Series, line_no: int) -> list[str]:
    if "lon" not in df.columns and "lat" not in df.columns:
        return []
    lon = row["lon"] if "lon" in df.columns else None
    lat = row["lat"] if "lat" in df.columns else None
    # После успешного разбора в ячейке уже число или None; при ошибке разбора
    # соседняя проверка диапазона не нужна.
    lon_empty = lon is None or (isinstance(lon, str) and not lon.strip())
    lat_empty = lat is None or (isinstance(lat, str) and not lat.strip())
    if lon_empty != lat_empty:
        return [
            f"Строка {line_no}: укажите и долготу (lon), и широту (lat), "
            "либо оставьте обе пустыми."
        ]
    return []
