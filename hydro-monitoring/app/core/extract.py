"""Независимое чтение CSV и XLSX с диагностикой и предпросмотром."""

from __future__ import annotations

import csv
import io
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl import load_workbook

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_ROWS = 50_000
MAX_HEADER_ROW = 1_000
MAX_COLUMNS = 1_000
MAX_XLSX_EXPANDED_BYTES = 100 * 1024 * 1024


@dataclass
class ExtractResult:
    frame: pd.DataFrame = field(default_factory=pd.DataFrame)
    file_name: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def columns(self) -> list[str]:
        return list(self.frame.columns)

    @property
    def row_count(self) -> int:
        return len(self.frame)

    def preview(self, limit: int = 100) -> pd.DataFrame:
        return self.frame.head(max(0, limit)).copy()


def read_source(file: Any) -> bytes:
    if isinstance(file, (bytes, bytearray)):
        data = bytes(file)
    elif isinstance(file, (str, Path)):
        with Path(file).open("rb") as stream:
            data = stream.read(MAX_FILE_BYTES + 1)
    else:
        if hasattr(file, "seek"):
            file.seek(0)
        data = file.read(MAX_FILE_BYTES + 1)
        if isinstance(data, str):
            data = data.encode("utf-8")
    if not data:
        raise ValueError("Файл пуст.")
    if len(data) > MAX_FILE_BYTES:
        raise ValueError("Размер файла превышает 10 МиБ.")
    return data


def _check_xlsx(data: bytes) -> None:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > MAX_XLSX_EXPANDED_BYTES:
            raise ValueError("Распакованный XLSX превышает 100 МиБ.")


def excel_sheets(data: bytes) -> list[str]:
    data = read_source(data)
    _check_xlsx(data)
    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=False)
    try:
        return list(workbook.sheetnames)
    finally:
        workbook.close()


def _decode_csv(data: bytes, encoding: str | None) -> tuple[str, str]:
    candidates = [encoding] if encoding else ["utf-8-sig", "cp1251"]
    for candidate in candidates:
        if candidate not in ("utf-8", "utf-8-sig", "cp1251", "windows-1251"):
            raise ValueError("Поддерживаются UTF-8 и Windows-1251.")
        try:
            return data.decode(candidate), candidate
        except UnicodeDecodeError:
            continue
    raise ValueError("Не удалось прочитать CSV в выбранной кодировке.")


def _csv_rows(data: bytes, header_row: int, encoding: str | None, delimiter: str | None,
              metadata: dict[str, Any]) -> list[list[Any]]:
    content, used_encoding = _decode_csv(data, encoding)
    lines = content.splitlines(keepends=True)
    if len(lines) < header_row:
        raise ValueError("Строка заголовка отсутствует.")
    if delimiter is None:
        try:
            delimiter = csv.Sniffer().sniff("".join(lines[header_row - 1:header_row + 20]), delimiters=",;\t").delimiter
        except csv.Error:
            delimiter = max((",", ";", "\t"), key=lines[header_row - 1].count)
    if delimiter not in (",", ";", "\t"):
        raise ValueError("Разделитель должен быть запятой, точкой с запятой или табуляцией.")
    metadata.update(encoding=used_encoding, delimiter=delimiter)
    reader = csv.reader(io.StringIO("".join(lines[header_row - 1:]), newline=""), delimiter=delimiter, strict=True)
    rows = []
    row_numbers = []
    previous_line = header_row - 1
    for row in reader:
        rows.append(row)
        row_numbers.append(previous_line + 1)
        previous_line = header_row - 1 + reader.line_num
        if len(rows) > MAX_ROWS + 1 or len(row) > MAX_COLUMNS:
            raise ValueError("Превышен предел строк или столбцов.")
    metadata["row_numbers"] = row_numbers
    return rows


def _xlsx_rows(data: bytes, sheet: str | None, header_row: int,
               metadata: dict[str, Any]) -> list[list[Any]]:
    _check_xlsx(data)
    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=False)
    try:
        metadata["sheets"] = list(workbook.sheetnames)
        sheet = sheet or workbook.sheetnames[0]
        if sheet not in workbook.sheetnames:
            raise ValueError("Лист Excel не найден.")
        metadata["sheet"] = sheet
        metadata["row_numbers"] = []
        ws = workbook[sheet]
        if ws.max_column and ws.max_column > MAX_COLUMNS:
            raise ValueError("Слишком много столбцов XLSX.")
        rows = []
        for cells in ws.iter_rows(min_row=header_row):
            metadata["row_numbers"].append(header_row + len(rows))
            row = []
            for cell in cells:
                if cell.data_type in ("f", "e"):
                    raise ValueError("Формулы и ошибки Excel не поддерживаются. Сохраните значения как данные.")
                value = cell.value
                # Сохраняем отображаемые нули простых числовых идентификаторов Excel.
                fmt = cell.number_format or ""
                if isinstance(value, int) and fmt and set(fmt) == {"0"}:
                    value = str(value).zfill(len(fmt))
                row.append(value)
            rows.append(row)
            if len(rows) > MAX_ROWS + 1:
                raise ValueError("Слишком много строк XLSX.")
        return rows
    finally:
        workbook.close()


def extract_file(file: Any, *, file_name: str, sheet: str | None = None,
                 header_row: int = 1, encoding: str | None = None,
                 delimiter: str | None = None) -> ExtractResult:
    """Единый результат чтения. Ошибки возвращаются в errors, БД не используется."""
    result = ExtractResult(file_name=file_name, metadata={"header_row": header_row})
    try:
        if not 1 <= header_row <= MAX_HEADER_ROW:
            raise ValueError("Недопустимый номер строки заголовков.")
        data = read_source(file)
        extension = Path(file_name).suffix.lower()
        result.metadata.update(format=extension, size_bytes=len(data))
        if extension == ".csv":
            rows = _csv_rows(data, header_row, encoding, delimiter, result.metadata)
        elif extension == ".xlsx":
            rows = _xlsx_rows(data, sheet, header_row, result.metadata)
        else:
            raise ValueError("Поддерживаются файлы CSV и XLSX.")
        if not rows or not any(value is not None and str(value).strip() for value in rows[0]):
            raise ValueError("Строка заголовков пуста или отсутствует.")
        headers = ["" if value is None else str(value).strip() for value in rows[0]]
        nonempty = [name for name in headers if name]
        if len(nonempty) != len(set(nonempty)):
            raise ValueError("В заголовке повторяются имена столбцов.")
        for index, name in enumerate(headers):
            if not name:
                candidate = f"Столбец {index + 1}"
                while candidate in headers:
                    candidate += "_"
                headers[index] = candidate
                result.warnings.append(f"Столбцу {index + 1} без заголовка присвоено имя {candidate}.")
        records = []
        source_rows = []
        empty_rows = 0
        for index, row in enumerate(rows[1:], start=1):
            if len(row) > len(headers):
                raise ValueError("В строках больше полей, чем в заголовке.")
            if all(value is None or value == "" for value in row):
                empty_rows += 1
                continue
            records.append(row + [None] * (len(headers) - len(row)))
            source_rows.append(result.metadata["row_numbers"][index])
        result.metadata["source_rows"] = source_rows
        frame = pd.DataFrame(records, columns=headers, dtype=object)
        empty_columns = [name for name in headers if frame[name].map(lambda v: v is None or v == "").all()] if records else []
        if empty_rows:
            result.warnings.append(f"Пропущено пустых строк: {empty_rows}.")
        if empty_columns:
            result.warnings.append("Пустые столбцы: " + ", ".join(empty_columns) + ".")
        result.frame = frame
    except Exception as exc:
        result.errors.append(f"Не удалось прочитать файл: {exc}")
    return result


def extract_table(data: bytes, *, file_name: str, sheet: str | None = None,
                  header_row: int = 1, encoding: str | None = None,
                  delimiter: str | None = None) -> pd.DataFrame:
    """Совместимый интерфейс для существующей страницы сопоставления."""
    result = extract_file(data, file_name=file_name, sheet=sheet, header_row=header_row,
                          encoding=encoding, delimiter=delimiter)
    if result.errors:
        raise ValueError("; ".join(result.errors))
    return result.frame
