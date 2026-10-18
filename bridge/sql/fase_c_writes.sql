-- Fase C: tablas aditivas para `POST /writes/{sheet_name}`.
-- NO ejecutar en producción sin autorización expresa.
-- No modifica el snapshot (`legacy_sheet_rows`) ni `active_migration`.

CREATE TABLE IF NOT EXISTS operational_rows (
    sheet_name  text        NOT NULL,
    company_id  text        NOT NULL,
    row_id      text        NOT NULL,
    payload     jsonb       NOT NULL,
    revision    integer     NOT NULL DEFAULT 1,
    deleted_at  timestamptz,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    updated_by  text,
    PRIMARY KEY (sheet_name, company_id, row_id)
);

CREATE INDEX IF NOT EXISTS operational_rows_empresa_idx
    ON operational_rows (sheet_name, company_id);

CREATE TABLE IF NOT EXISTS write_log (
    operation_id uuid        PRIMARY KEY,
    sheet_name   text        NOT NULL,
    company_id   text        NOT NULL,
    row_id       text        NOT NULL,
    op           text        NOT NULL,
    revision     integer     NOT NULL,
    status       text        NOT NULL,
    applied_at   timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS write_log_hoja_empresa_idx
    ON write_log (sheet_name, company_id, applied_at);
