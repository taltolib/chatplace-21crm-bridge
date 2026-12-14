-- Video (Instagram post) -> CRM xizmat jadvali
CREATE TABLE IF NOT EXISTS media_services (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    video_key       TEXT NOT NULL UNIQUE,      -- post havolasidagi kod (masalan ABC123) yoki media_id
    permalink       TEXT,
    crm_service_id  INTEGER,
    service_name    TEXT,
    status          TEXT NOT NULL DEFAULT 'pending',   -- pending | active
    assigned_by     INTEGER,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at      TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Har bir murojaat (outbox): CRM ishlamasa ham yo'qolmaydi
CREATE TABLE IF NOT EXISTS leads (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    idempotency_key     TEXT NOT NULL UNIQUE,
    video_key           TEXT,
    instagram_username  TEXT,
    name                TEXT,
    phone               TEXT NOT NULL,
    crm_service_id      INTEGER,
    service_label       TEXT,
    description         TEXT,
    source              TEXT,
    type                TEXT,
    due_date            TEXT,
    status              TEXT NOT NULL DEFAULT 'pending',   -- pending | sending | sent | failed
    attempts            INTEGER NOT NULL DEFAULT 0,
    next_attempt_at     REAL NOT NULL DEFAULT 0,
    last_error          TEXT,
    crm_client_id       INTEGER,
    crm_lead_id         INTEGER,
    created_at          TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at          TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_leads_status ON leads(status, next_attempt_at);

-- CRM / ChatPlace / Telegram xatolari jurnali
CREATE TABLE IF NOT EXISTS event_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source      TEXT NOT NULL,
    operation   TEXT,
    http_status INTEGER,
    message     TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Telegram bot holati (masalan, admin qaysi video uchun xizmat qidiryapti)
CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT
);
