# ЗАДАНИЕ ДЛЯ ИИ-АГЕНТА: каркас проекта «Система данных гидроэкологического мониторинга рек»

## 0. Роль и цель

Ты — старший Python/PostgreSQL-разработчик. Создай **минимально работающий каркас** проекта в пустой папке `hydro-monitoring/`.
Проект запускается одной командой `docker compose up --build` и даёт:

1. БД PostgreSQL + PostGIS + TimescaleDB со схемой из раздела 4.
2. Веб-интерфейс на Streamlit, в котором можно:
   - **загрузить CSV** в любую таблицу БД;
   - **просматривать** все записи любой таблицы;
   - **редактировать** записи (изменение, добавление, удаление строк).

Больше ничего не делай. Никакой авторизации, Airflow, Metabase, Grafana, графиков, карт, REST API, Alembic, асинхронности, ORM-моделей. Не добавляй функциональность «на будущее».

## 1. Правила работы

- Сначала создай все файлы, затем проверь проект (раздел 9), затем выведи итоговый отчёт (раздел 10).
- Не выдумывай таблицы и столбцы сверх раздела 4. Любое отклонение — только из списка «Допущения» (раздел 11) и явно упомянуть в отчёте.
- Если что-то нельзя проверить (например, нет Docker в среде), так и скажи; не утверждай, что проверено, если не запускал.
- Код на Python 3.12, типизация где уместно, комментарии и тексты интерфейса — **на русском**, имена таблиц/столбцов/переменных — **на английском**.
- Все секреты и параметры подключения — только через переменные окружения (`.env`), `.env` в `.gitignore`, в репозитории лежит `.env.example`.

## 2. Технологический стек (фиксированный)

| Слой | Выбор |
|---|---|
| БД | образ `timescale/timescaledb-ha:pg16` (в нём уже есть PostGIS и TimescaleDB) |
| UI | Streamlit |
| Доступ к БД | SQLAlchemy 2.x (Core, `text()`), драйвер `psycopg2-binary` |
| Данные | pandas |
| Тесты | pytest |
| Запуск | Docker Compose (сервисы `db` и `app`) |

`requirements.txt` (версии закрепи, но без экзотики): `streamlit`, `pandas`, `SQLAlchemy>=2.0`, `psycopg2-binary`, `pytest`.

## 3. Структура репозитория

```
hydro-monitoring/
├── docker-compose.yml
├── .env.example
├── .gitignore
├── README.md
├── db/
│   └── init/
│       ├── 01_extensions.sql
│       ├── 02_schema.sql
│       └── 03_seed.sql
├── app/
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── main.py                 # точка входа Streamlit, навигация
│   ├── core/
│   │   ├── __init__.py
│   │   ├── db.py               # engine из переменных окружения
│   │   ├── registry.py         # описание всех таблиц (раздел 6)
│   │   ├── crud.py             # чтение/запись данных
│   │   └── csv_import.py       # валидация и загрузка CSV
│   └── pages/
│       ├── 1_Просмотр_и_редактирование.py
│       └── 2_Загрузка_CSV.py
├── sample_data/                # примеры CSV для каждой таблицы (раздел 8)

```

## 4. Схема БД (логическая модель с диаграммы)

Центральная сущность — `sampling_events` (событие отбора пробы). Слева — «кто/где/откуда» (`river → stations`, `data_sources`, `people → role`), справа — три типа результатов (`measurements`, `taxa_occurrences`, `sediment_samples`) и справочники (`parameters`, `units`, `taxa`, `methods`).

**Исправь опечатки с диаграммы:** `parameter_id` (не `paraneter_id`), `method_id` (не `metod`), таблица `methods` (не `metods`). Имена таблиц — строчными: `river`, `stations`, `data_sources`, `people`, `role`, `sampling_events`, `measurements`, `parameters`, `units`, `taxa_occurrences`, `taxa`, `sediment_samples`, `methods`.

Создай именно такой DDL (допустимо мелкое форматирование):

```sql
-- 01_extensions.sql
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS timescaledb;
```

```sql
-- 02_schema.sql

-- ===== Справочники и «кто» =====
CREATE TABLE role (
    id    SERIAL PRIMARY KEY,
    name  TEXT NOT NULL UNIQUE
);

CREATE TABLE people (
    id       SERIAL PRIMARY KEY,
    name     TEXT NOT NULL,
    role_id  INT REFERENCES role(id),
    contact  TEXT
);

-- Проекты/экспедиции/курсовые/дипломы/НИР: период, руководитель
CREATE TABLE data_sources (
    id            SERIAL PRIMARY KEY,
    name          TEXT NOT NULL,
    lead_id       INT REFERENCES people(id),
    period_start  DATE,
    period_end    DATE
);

-- ===== «Где» =====
CREATE TABLE river (
    id      SERIAL PRIMARY KEY,
    name    TEXT NOT NULL UNIQUE,
    geom    geometry(Geometry, 4326)          -- PostGIS, может быть NULL
);

CREATE TABLE stations (
    id        SERIAL PRIMARY KEY,
    river_id  INT NOT NULL REFERENCES river(id),
    name      TEXT,
    geom      geometry(Point, 4326)           -- PostGIS, долгота/широта WGS84
);
CREATE INDEX stations_geom_idx ON stations USING GIST (geom);

-- ===== Справочники результатов =====
CREATE TABLE units (
    id    SERIAL PRIMARY KEY,
    name  TEXT NOT NULL UNIQUE
);

CREATE TABLE methods (
    id    SERIAL PRIMARY KEY,
    name  TEXT NOT NULL UNIQUE
);

CREATE TABLE parameters (
    id         SERIAL PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,
    pdk_limit  DOUBLE PRECISION
);

CREATE TABLE taxa (
    id    SERIAL PRIMARY KEY,
    name  TEXT NOT NULL UNIQUE
);

-- ===== Ядро: событие отбора пробы =====
CREATE TABLE sampling_events (
    id          SERIAL PRIMARY KEY,
    station_id  INT NOT NULL REFERENCES stations(id),
    event_date  DATE NOT NULL,
    source_id   INT REFERENCES data_sources(id),
    person_id   INT REFERENCES people(id),
    conditions  TEXT
);
CREATE INDEX sampling_events_station_date_idx ON sampling_events (station_id, event_date);

-- ===== Результаты =====
-- measurements: гидрохимия и гидрология (TimescaleDB hypertable по measured_at)
CREATE TABLE measurements (
    id            BIGSERIAL,
    event_id      INT NOT NULL REFERENCES sampling_events(id),
    parameter_id  INT NOT NULL REFERENCES parameters(id),
    value         DOUBLE PRECISION NOT NULL,
    unit_id       INT REFERENCES units(id),
    method_id     INT REFERENCES methods(id),
    qa_flag       TEXT NOT NULL DEFAULT 'raw'
                  CHECK (qa_flag IN ('raw', 'checked', 'validated')),
    measured_at   TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (id, measured_at)
);

-- measured_at заполняется датой события, если не передан явно
CREATE OR REPLACE FUNCTION measurements_set_measured_at() RETURNS trigger AS $$
BEGIN
    IF NEW.measured_at IS NULL THEN
        SELECT event_date::timestamptz INTO NEW.measured_at
        FROM sampling_events WHERE id = NEW.event_id;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER measurements_set_measured_at_trg
BEFORE INSERT ON measurements
FOR EACH ROW EXECUTE FUNCTION measurements_set_measured_at();

SELECT create_hypertable('measurements', 'measured_at', if_not_exists => TRUE);
CREATE INDEX measurements_event_idx ON measurements (event_id);
CREATE INDEX measurements_param_time_idx ON measurements (parameter_id, measured_at DESC);

-- taxa_occurrences: гидробиология
CREATE TABLE taxa_occurrences (
    id          SERIAL PRIMARY KEY,
    event_id    INT NOT NULL REFERENCES sampling_events(id),
    taxon_id    INT NOT NULL REFERENCES taxa(id),
    count       INT,
    life_stage  TEXT,
    method_id   INT REFERENCES methods(id)
);

-- sediment_samples: донные отложения
CREATE TABLE sediment_samples (
    id           SERIAL PRIMARY KEY,
    event_id     INT NOT NULL REFERENCES sampling_events(id),
    layer_depth  DOUBLE PRECISION,
    fraction     TEXT,
    method_id    INT REFERENCES methods(id)
);
```

**Важно про TimescaleDB:** в hypertable первичный ключ обязан содержать столбец партиционирования, поэтому PK у `measurements` составной `(id, measured_at)`. В остальной системе строка адресуется по `id` (на практике он уникален из-за последовательности).

### 03_seed.sql — минимальные справочники
Вставь с `ON CONFLICT DO NOTHING`:
- `role`: «Руководитель», «Сотрудник», «Аспирант», «Студент».
- `units`: «мг/л», «мкг/л», «°C», «ед. pH», «см», «м³/с».
- `methods`: «Полевой замер», «Титриметрия», «Фотометрия», «Гранулометрия», «Ручной сбор макрозообентоса».
- `parameters` (name, pdk_limit): «pH» (NULL), «Растворённый кислород» (NULL), «Нитраты» (45), «Температура воды» (NULL).
- `taxa`: «Chironomidae», «Ephemeroptera», «Gammarus lacustris».

## 5. Docker

**docker-compose.yml**
- `db`: образ `timescale/timescaledb-ha:pg16`, переменные `POSTGRES_USER/PASSWORD/DB` из `.env`, том для данных (именованный volume), `./db/init:/docker-entrypoint-initdb.d:ro`, healthcheck `pg_isready`, порт наружу `5432` (можно переопределить в `.env`).
  - Проверь по документации образа, куда монтировать init-скрипты и какой путь у PGDATA, чтобы они реально выполнились при первом запуске. Если у образа `-ha` иной путь/пользователь — подстрой том и права, но не меняй образ без необходимости.
- `app`: сборка из `./app`, `depends_on` с условием `service_healthy`, порт `8501`, переменные подключения из `.env`, `command: streamlit run main.py --server.address=0.0.0.0`.

**.env.example**: `POSTGRES_USER=hydro`, `POSTGRES_PASSWORD=change_me`, `POSTGRES_DB=hydro`, `POSTGRES_HOST=db`, `POSTGRES_PORT=5432`.

## 6. Реестр таблиц (`app/core/registry.py`)

Один словарь/dataclass-описание для каждой из 13 таблиц — вся логика UI и CSV строится на нём (никакого отдельного кода на каждую таблицу):

```python
@dataclass
class TableSpec:
    name: str                       # имя таблицы
    pk: str                         # "id"
    columns: list[str]              # столбцы для UI/CSV (в порядке отображения)
    required: list[str]             # обязательные при импорте (NOT NULL без default)
    geom: str | None = None         # имя geometry-столбца, если есть
    readonly: list[str] = ()        # нередактируемые в UI (pk, measured_at)
    title_ru: str = ""              # название для интерфейса
```

Особенности:
- **`stations`**: геометрия в UI и CSV представлена столбцами `lon` и `lat` (WGS84). При чтении: `ST_X(geom) AS lon, ST_Y(geom) AS lat`. При записи: `ST_SetSRID(ST_MakePoint(lon, lat), 4326)`. Если `lon`/`lat` пустые — `geom = NULL`.
- **`river`**: геометрия в UI показывается как WKT (`ST_AsText(geom)`), **только для чтения**; в CSV столбец `wkt` (необязательный) → `ST_GeomFromText(wkt, 4326)`.
- **`measurements`**: `measured_at` — read-only в UI; при вставке может быть не указан (заполнит триггер). В CSV необязателен.
- Сортировка по умолчанию — по `pk`.

## 7. Приложение Streamlit

### `core/db.py`
`get_engine()` — SQLAlchemy engine из переменных окружения, кэшируется через `st.cache_resource`. `pool_pre_ping=True`.

### `core/crud.py`
- `fetch_table(spec, limit, offset, search=None) -> pd.DataFrame` — чтение с пагинацией (по умолчанию 500 строк на страницу), общий `count(*)` отдельной функцией. Имена таблиц/столбцов брать **только из реестра** (не из пользовательского ввода), значения — только параметрами `:param`.
- `fetch_fk_options(table) -> dict[id, label]` — для внешних ключей (label = `name`, для `sampling_events` — `id: дата / станция`). Нужно, чтобы в редакторе внешние ключи были выпадающими списками (`st.column_config.SelectboxColumn`) — если это сильно усложняет код, достаточно числового поля, но тогда сообщи об этом в отчёте.
- `apply_changes(spec, original_df, edited_df)` — вычисляет по `pk` три набора: изменённые, добавленные (pk пуст), удалённые строки и выполняет их **в одной транзакции** (`engine.begin()`). Возвращает счётчики. Ошибки БД (нарушение FK, NOT NULL, CHECK) перехватывать и возвращать понятным русским сообщением, транзакция откатывается целиком.
- Для таблиц с geom — преобразование `lon/lat` → геометрия при INSERT/UPDATE (раздел 6).

### `core/csv_import.py`
- `read_csv(file) -> DataFrame`: разделитель определять автоматически (`,` или `;`), кодировка `utf-8-sig`, при неудаче — `cp1251`. Строки как `str`, затем приведение типов по столбцам.
- `validate(spec, df) -> list[str]` (список ошибок на русском, пустой = ок):
  - есть все `required` столбцы; неизвестные столбцы → ошибка со списком допустимых;
  - нет пустых значений в `required`;
  - числовые столбцы приводятся к числам (десятичная запятая допустима), даты — к ISO `YYYY-MM-DD`;
  - `qa_flag` ∈ {raw, checked, validated};
  - `lon` ∈ [-180, 180], `lat` ∈ [-90, 90];
  - ошибки указывают номер строки CSV.
- `load(spec, df) -> int`: вставка **одной транзакцией** (всё или ничего). Если в CSV есть столбец `id` — вставлять с ним и затем выровнять последовательность (`setval(pg_get_serial_sequence(...), max(id))`); если нет — id генерируется БД. Для справочников (`role`, `units`, `methods`, `parameters`, `taxa`, `river`) при конфликте по `name` — `ON CONFLICT (name) DO NOTHING` (повторная загрузка не создаёт дубликатов).

### `main.py`
Заголовок, краткое описание, статус подключения к БД (✅/❌ с текстом ошибки), количество строк в каждой таблице (маленькая таблица-сводка). Навигация — через папку `pages/`.

### Страница «Просмотр и редактирование»
1. `selectbox` выбора таблицы (по `title_ru`).
2. Пагинация (номер страницы, размер страницы), поле быстрого текстового поиска по текстовым столбцам (`ILIKE`, параметризованный).
3. `st.data_editor(df, num_rows="dynamic", disabled=spec.readonly, key=...)`.
4. Кнопка «Сохранить изменения» → `apply_changes`, показать `st.success` с числом изменённых/добавленных/удалённых строк или `st.error` с причиной. После успеха — обновить данные (`st.rerun`).
5. Кнопка «Скачать как CSV» текущей страницы.
6. Удаление строк — с предупреждением: «Удаление строки необратимо; связанные записи могут блокировать удаление».

### Страница «Загрузка CSV»
1. `selectbox` таблицы + блок-подсказка: список столбцов, обязательные отмечены, пример первой строки.
2. Кнопка скачивания **шаблона CSV** (только заголовки) для выбранной таблицы.
3. `file_uploader` (`.csv`).
4. Предпросмотр первых 20 строк, результат `validate` (ошибки списком).
5. Кнопка «Загрузить в БД» — активна только если ошибок нет; по результату — число вставленных строк.

## 8. Примеры данных (`sample_data/`)

Создай согласованные CSV (заголовки = столбцы из реестра, внешние ключи ссылаются друг на друга корректно) и в `README.md` укажи **порядок загрузки**, учитывающий внешние ключи:

`river → people → data_sources → stations → sampling_events → measurements → taxa_occurrences → sediment_samples`
(справочники `role`, `units`, `methods`, `parameters`, `taxa` уже заполнены seed-скриптом; в sample_data положи дополнительные примеры для `river`, `people`, `data_sources`, `stations`, `sampling_events`, `measurements`, `taxa_occurrences`, `sediment_samples` — по 3–5 строк, реалистичные данные, например р. Обь/Иня, станции с координатами в районе Новосибирска).

## 9. Тесты и самопроверка

- `tests/test_csv_import.py` (без БД): валидный CSV проходит; отсутствует обязательный столбец; неизвестный столбец; пустое обязательное значение; неверный `qa_flag`; `lon` вне диапазона; десятичная запятая; разделитель `;`.
- `tests/test_schema_smoke.py` (с БД, `pytest.skip`, если подключиться нельзя): существуют все 13 таблиц; `measurements` — hypertable (`timescaledb_information.hypertables`); расширения `postgis` и `timescaledb` установлены; вставка в `measurements` без `measured_at` заполняет его датой события.

Самопроверка (выполни, что возможно в твоей среде, и честно сообщи результат):
1. `docker compose up --build -d` поднимается без ошибок, `db` — healthy.
2. `docker compose exec db psql -U $POSTGRES_USER -d $POSTGRES_DB -c "\dt"` показывает 13 таблиц.
3. `pytest` проходит.
4. Приложение открывается на `http://localhost:8501`, загрузка sample CSV в порядке из раздела 8 проходит, просмотр и редактирование работают.

Если Docker недоступен, как минимум: `python -m compileall app`, `pytest tests/test_csv_import.py`, и явно напиши, что интеграционная проверка не выполнялась.

## 10. README.md и итоговый отчёт

**README.md** (на русском, коротко): что это; требования (Docker); запуск (`cp .env.example .env`, `docker compose up --build`); адрес UI; порядок загрузки sample CSV; как подключиться к БД извне (`psql`/QGIS: host/port/user из `.env`); как сбросить БД (`docker compose down -v`); структура проекта; что намеренно не реализовано.

**Итоговый отчёт в чате:** дерево файлов; что проверено и как; что НЕ проверено; список отклонений от диаграммы (раздел 11); известные ограничения.

## 11. Допущения и отклонения от диаграммы (единственные разрешённые)

1. Исправлены опечатки: `parameter_id`, `method_id`, `methods`.
2. В `stations` добавлено текстовое поле `name` (на диаграмме отсутствует, но без него станцию не опознать).
3. В `data_sources` добавлены `period_start`, `period_end` (из примечания на диаграмме: «период, руководитель»).
4. В `measurements` добавлен `measured_at TIMESTAMPTZ` (нужен TimescaleDB для hypertable; по умолчанию = дате события, заполняется триггером); PK составной `(id, measured_at)`.
5. Столбец `date` в `sampling_events` назван `event_date` (избегаем зарезервированного слова).
6. Координаты `river.coordinates`/`stations.coordinates` реализованы как PostGIS-столбец `geom` (SRID 4326).
7. Добавлены индексы, `UNIQUE` на `name` в справочниках и `CHECK` на `qa_flag`.

Других отклонений не допускается.
