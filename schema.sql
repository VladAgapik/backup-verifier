-- Приложение хранит даты в UTC, ISO 8601. Одна строка сканирования на источник.
PRAGMA foreign_keys = ON;
PRAGMA application_id = 0x42564D31;
PRAGMA user_version = 2;
PRAGMA journal_mode = WAL;
CREATE TABLE IF NOT EXISTS backup_sources (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    system_type TEXT NOT NULL,
    directory_path TEXT NOT NULL UNIQUE,
    expected_interval_hours INTEGER NOT NULL CHECK(expected_interval_hours > 0),
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1))
);
CREATE TABLE IF NOT EXISTS backup_files (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES backup_sources(id),
    file_path TEXT NOT NULL,
    size_bytes INTEGER NOT NULL CHECK(size_bytes >= 0),
    reference_sha256 TEXT CHECK(length(reference_sha256)=64),
    first_seen_at TEXT NOT NULL,
    modified_at TEXT,
    UNIQUE(source_id, file_path)
);
CREATE TABLE IF NOT EXISTS verification_schedules (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL UNIQUE REFERENCES backup_sources(id),
    interval_minutes INTEGER NOT NULL CHECK(interval_minutes > 0),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
    last_run_at TEXT
);
CREATE TABLE IF NOT EXISTS source_scans (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES backup_sources(id),
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    mode TEXT NOT NULL CHECK(mode IN ('MANUAL','SCHEDULED')),
    freshness TEXT NOT NULL CHECK(freshness IN ('FRESH','STALE','EMPTY','UNAVAILABLE','FUTURE')),
    latest_at TEXT,
    threshold_hours INTEGER NOT NULL,
    message TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS verification_runs (
    id INTEGER PRIMARY KEY,
    scan_id INTEGER NOT NULL REFERENCES source_scans(id),
    file_id INTEGER NOT NULL REFERENCES backup_files(id),
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    actual_sha256 TEXT,
    expected_sha256 TEXT,
    status TEXT NOT NULL CHECK(status IN ('SUCCESS','UNVERIFIED','FAILED','ERROR')),
    db_status TEXT NOT NULL CHECK(db_status IN ('PASSED','FAILED','SKIPPED')),
    zip_status TEXT NOT NULL CHECK(zip_status IN ('PASSED','FAILED','SKIPPED')),
    message TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES backup_sources(id),
    scan_id INTEGER NOT NULL REFERENCES source_scans(id),
    run_id INTEGER REFERENCES verification_runs(id),
    severity TEXT NOT NULL CHECK(severity IN ('WARNING','ERROR')),
    message TEXT NOT NULL,
    created_at TEXT NOT NULL,
    read_at TEXT
);
CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY,
    action TEXT NOT NULL, details TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS scans_latest ON source_scans(source_id,id DESC);
CREATE INDEX IF NOT EXISTS runs_scan ON verification_runs(scan_id);
CREATE INDEX IF NOT EXISTS runs_file ON verification_runs(file_id,id DESC);
CREATE INDEX IF NOT EXISTS unread ON alerts(read_at,id DESC);
