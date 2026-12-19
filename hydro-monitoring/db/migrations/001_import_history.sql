-- Применять отдельно после подтверждения владельца базы.
BEGIN;
CREATE TABLE import_mappings (
    id BIGSERIAL PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    rules JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE import_batches (
    id BIGSERIAL PRIMARY KEY,
    file_name TEXT NOT NULL,
    file_sha256 CHAR(64) NOT NULL,
    import_sha256 CHAR(64) NOT NULL,
    settings JSONB NOT NULL,
    mapping_id BIGINT REFERENCES import_mappings(id),
    status TEXT NOT NULL CHECK (status IN ('running', 'success', 'failed')),
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    event_count INTEGER NOT NULL DEFAULT 0 CHECK (event_count >= 0),
    measurement_count INTEGER NOT NULL DEFAULT 0 CHECK (measurement_count >= 0),
    error_message TEXT
);
CREATE UNIQUE INDEX import_batches_active_hash ON import_batches(import_sha256)
    WHERE status IN ('running', 'success');
CREATE TABLE import_errors (
    id BIGSERIAL PRIMARY KEY,
    batch_id BIGINT NOT NULL REFERENCES import_batches(id),
    severity TEXT NOT NULL CHECK (severity IN ('ERROR', 'WARNING')),
    code TEXT NOT NULL,
    source_row INTEGER,
    source_column TEXT,
    description TEXT NOT NULL
);
-- Связь результата с загрузкой без изменения hypertable.
CREATE TABLE import_measurements (
    batch_id BIGINT NOT NULL REFERENCES import_batches(id),
    measurement_id BIGINT NOT NULL,
    measured_at TIMESTAMPTZ NOT NULL,
    source_row INTEGER NOT NULL,
    source_column TEXT NOT NULL,
    PRIMARY KEY (batch_id, source_row, source_column),
    FOREIGN KEY (measurement_id, measured_at) REFERENCES measurements(id, measured_at)
);
COMMIT;
