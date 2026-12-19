"""Создание синтетических файлов для проверки извлечения."""

from pathlib import Path

from openpyxl import Workbook

ROOT = Path(__file__).parent

(ROOT / "cp1251_semicolon.csv").write_bytes(
    "Архив проб\nСтанция;Дата;NH4\n0012;12.05.2020;0,45\n;;\n0003;13.05.2020;0,51\n".encode("cp1251")
)
(ROOT / "tab_long.csv").write_text(
    "Станция\tДата\tПоказатель\tЗначение\n0012\t2020-05-12\tO2\t8.5\n", encoding="utf-8"
)
(ROOT / "bad_columns.csv").write_text("a,b\n1,2,3\n", encoding="utf-8")
(ROOT / "bad_quotes.csv").write_text('a,b\n"незакрыто,2\n', encoding="utf-8")

book = Workbook()
sheet = book.active
sheet.title = "Широкая"
sheet.append(["Архив наблюдений"])
sheet.append(["Станция", "Дата", "NH4", "O2", None])
sheet.append([12, "12.05.2020", 0.45, 8.5, None])
sheet["A3"].number_format = "0000"
sheet.append([None] * 5)
long = book.create_sheet("Длинная")
long.append(["Станция", "Дата", "Показатель", "Значение"])
long.append(["0003", "2020-05-13", "O2", 9.2])
bad = book.create_sheet("Формула")
bad.append(["Станция", "Значение"])
bad.append(["0001", "=1+1"])
book.save(ROOT / "structures.xlsx")
