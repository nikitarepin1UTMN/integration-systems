-- БД исторических данных (Система 2).
-- Хранит все детали, которые когда-либо приходили из CMS, в том числе удалённые.

CREATE TABLE IF NOT EXISTS spares (
    spare_code        TEXT PRIMARY KEY,
    spare_name        TEXT,
    spare_description TEXT,
    spare_type        TEXT,
    spare_status      TEXT,
    price             TEXT,        -- строкой, как отдаёт CMS: без потерь на округлении
    quantity          INTEGER,
    updated_at        TEXT,        -- значение updatedAt из CMS без преобразований
    is_deleted        BOOLEAN     NOT NULL DEFAULT FALSE,
    first_seen_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted_at        TIMESTAMPTZ
);

-- Журнал версий: каждая новая или изменённая версия детали.
CREATE TABLE IF NOT EXISTS spares_history (
    id                BIGSERIAL PRIMARY KEY,
    spare_code        TEXT        NOT NULL,
    spare_name        TEXT,
    spare_description TEXT,
    spare_type        TEXT,
    spare_status      TEXT,
    price             TEXT,
    quantity          INTEGER,
    updated_at        TEXT,
    is_deleted        BOOLEAN     NOT NULL,
    recorded_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS spares_history_code_idx ON spares_history (spare_code);

CREATE OR REPLACE FUNCTION log_spare_version() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'INSERT' OR (
        NEW.spare_name, NEW.spare_description, NEW.spare_type, NEW.spare_status,
        NEW.price, NEW.quantity, NEW.updated_at, NEW.is_deleted
    ) IS DISTINCT FROM (
        OLD.spare_name, OLD.spare_description, OLD.spare_type, OLD.spare_status,
        OLD.price, OLD.quantity, OLD.updated_at, OLD.is_deleted
    ) THEN
        INSERT INTO spares_history (
            spare_code, spare_name, spare_description, spare_type, spare_status,
            price, quantity, updated_at, is_deleted
        ) VALUES (
            NEW.spare_code, NEW.spare_name, NEW.spare_description, NEW.spare_type,
            NEW.spare_status, NEW.price, NEW.quantity, NEW.updated_at, NEW.is_deleted
        );
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS spares_versioning ON spares;
CREATE TRIGGER spares_versioning
    AFTER INSERT OR UPDATE ON spares
    FOR EACH ROW EXECUTE FUNCTION log_spare_version();

-- Журнал запусков синхронизации и ответов Report API.
CREATE TABLE IF NOT EXISTS sync_runs (
    id             BIGSERIAL PRIMARY KEY,
    started_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    received       INTEGER,
    inserted       INTEGER,
    updated        INTEGER,
    deleted        INTEGER,
    csv_rows       INTEGER,
    report_result  INTEGER,
    report_period  INTEGER,
    report_message TEXT
);
