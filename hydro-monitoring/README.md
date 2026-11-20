# Система данных гидроэкологического мониторинга рек

Минимальный каркас: PostgreSQL + PostGIS + TimescaleDB и веб-интерфейс Streamlit. 
Можно загрузить CSV в любую таблицу, просмотреть записи и изменить, добавить или удалить строки.

Авторизации, карт, графиков, REST API и оркестрации здесь нет.

## Требования

- Docker и Docker Compose v2

## Запуск

```bash
cp .env.example .env
docker compose up --build
```

В PowerShell файл окружения копируется так: `copy .env.example .env`.

Интерфейс: <http://localhost:8501>

Пароль базы по умолчанию — `change_me`. Его меняют в `.env` до первого запуска.

## Порядок загрузки примеров

Каталог `sample_data/`. Справочники `role`, `units`, `methods`, `parameters`, `taxa` уже заполнены
при инициализации базы. Остальное загружают по одному файлу, сверху вниз:

1. `river.csv`
2. `people.csv`
3. `data_sources.csv`
4. `stations.csv`
5. `sampling_events.csv`
6. `measurements.csv`
7. `taxa_occurrences.csv`
8. `sediment_samples.csv`

Примеры рассчитаны на чистую базу: в них указаны `id`, а внешние ключи ссылаются на строки seed-скрипта
в порядке вставки.

| Справочник | id | Значение |
|---|---|---|
| role | 1–4 | Руководитель, Сотрудник, Аспирант, Студент |
| units | 1–6 | мг/л, мкг/л, °C, ед. pH, см, м³/с |
| methods | 1–5 | Полевой замер, Титриметрия, Фотометрия, Гранулометрия, Ручной сбор макрозообентоса |
| parameters | 1–4 | pH, Растворённый кислород, Нитраты (ПДК 45), Температура воды |
| taxa | 1–3 | Chironomidae, Ephemeroptera, Gammarus lacustris |

Повторная загрузка справочника или реки с тем же `name` не создаёт дубликат. Для остальных таблиц повтор
с теми же `id` завершится ошибкой уникальности.

## Подключение к базе снаружи

Из `.env`: пользователь `hydro`, база `hydro`, пароль `POSTGRES_PASSWORD`, порт `POSTGRES_PORT` 
(по умолчанию 5432).

```bash
psql -h localhost -p 5432 -U hydro -d hydro
```

В QGIS тот же набор: host `localhost`, port `5432`, database `hydro`, user `hydro`. 
Координаты станций и рек — PostGIS, SRID 4326. Внутри сети Compose хост называется `db`, порт контейнера всегда 5432.
`POSTGRES_PORT` в `.env` — это порт на вашей машине.

## Сброс базы

```bash
docker compose down -v
```

Следующий `docker compose up --build` создаст пустую базу и снова выполнит скрипты из `db/init/`.

## Тесты

```bash
pytest
```

`tests/test_csv_import.py` не требует базу. `tests/test_schema_smoke.py` пропускается, если подключиться нельзя.
С хоста он пробует `POSTGRES_HOST` из `.env`, а если это имя `db` — ещё и `127.0.0.1`.

## Структура

```
hydro-monitoring/
├── docker-compose.yml
├── .env.example
├── README.md
├── pytest.ini
├── db/init/          # расширения, схема, справочники
├── app/              # Streamlit
├── sample_data/      # примеры CSV
└── tests/
```

## Намеренно не реализовано

Авторизация, Airflow, Metabase, Grafana, графики, карты, REST API, Alembic, асинхронный доступ и ORM-модели.
