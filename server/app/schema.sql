CREATE TABLE IF NOT EXISTS devices (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        TEXT NOT NULL,
    token_hash  TEXT NOT NULL UNIQUE,
    last_seen   TIMESTAMPTZ,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- (device_id, ts) is the idempotency key: a redelivered batch inserts nothing.
CREATE TABLE IF NOT EXISTS samples (
    device_id    BIGINT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    ts           TIMESTAMPTZ NOT NULL,
    cpu_pct      REAL NOT NULL,
    mem_pct      REAL NOT NULL,
    disk_pct     REAL NOT NULL,
    battery_pct  REAL,
    on_ac        BOOLEAN,
    processes    JSONB NOT NULL DEFAULT '[]',
    PRIMARY KEY (device_id, ts)
);

CREATE TABLE IF NOT EXISTS samples_1m (
    device_id    BIGINT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    ts           TIMESTAMPTZ NOT NULL,
    cpu_pct      REAL NOT NULL,
    mem_pct      REAL NOT NULL,
    disk_pct     REAL NOT NULL,
    battery_pct  REAL,
    PRIMARY KEY (device_id, ts)
);

CREATE TABLE IF NOT EXISTS incidents (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    device_id    BIGINT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    kind         TEXT NOT NULL,
    detail       TEXT NOT NULL,
    opened_at    TIMESTAMPTZ NOT NULL,
    resolved_at  TIMESTAMPTZ,
    report       JSONB
);

-- At most one open incident of each kind per device, even with several workers.
CREATE UNIQUE INDEX IF NOT EXISTS one_open_incident
    ON incidents (device_id, kind) WHERE resolved_at IS NULL;

-- Use TimescaleDB chunking for the raw table when the extension is available.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'timescaledb') THEN
        CREATE EXTENSION IF NOT EXISTS timescaledb;
        PERFORM create_hypertable('samples', 'ts', if_not_exists => TRUE, migrate_data => TRUE);
    END IF;
END $$;
