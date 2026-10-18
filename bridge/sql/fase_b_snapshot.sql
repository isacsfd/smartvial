-- Esquema del snapshot del puente (fase B): tablas requeridas por el
-- importador, la vista unificada y el auditor de identidad.
-- NO EJECUTADO. Solo para inicializar una base PostgreSQL AISLADA de prueba.
-- Columnas derivadas del uso real en `src/repository.py` (sin inventar nada:
-- son exactamente las consultadas/insertadas por el código).
-- Idempotente (CREATE ... IF NOT EXISTS).

CREATE TABLE IF NOT EXISTS migration_batches (
    id                    uuid PRIMARY KEY,
    source_spreadsheet_id text        NOT NULL,
    status                text        NOT NULL DEFAULT 'running',
    notes                 text,
    row_counts            jsonb,
    checksum              text,
    completed_at          timestamptz,
    created_at            timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS legacy_sheet_rows (
    batch_id          uuid  NOT NULL REFERENCES migration_batches(id),
    sheet_name        text  NOT NULL,
    source_row_number integer NOT NULL,
    record_id         text,
    company_id        text,
    payload           jsonb NOT NULL,
    imported_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (batch_id, sheet_name, source_row_number)
);

CREATE INDEX IF NOT EXISTS legacy_sheet_rows_hoja_empresa_idx
    ON legacy_sheet_rows (batch_id, sheet_name, company_id);

CREATE TABLE IF NOT EXISTS active_migration (
    singleton boolean PRIMARY KEY DEFAULT TRUE CHECK (singleton),
    batch_id  uuid REFERENCES migration_batches(id)
);

-- Las tablas de escritura operativa viven en `fase_c_writes.sql`
-- (operational_rows, write_log) y también son aditivas.
