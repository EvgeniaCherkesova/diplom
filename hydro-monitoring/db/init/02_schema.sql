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
ALTER TABLE stations ADD CONSTRAINT stations_geom_lon_lat_check
    CHECK (geom IS NULL OR (ST_X(geom) BETWEEN -180 AND 180 AND ST_Y(geom) BETWEEN -90 AND 90));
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
