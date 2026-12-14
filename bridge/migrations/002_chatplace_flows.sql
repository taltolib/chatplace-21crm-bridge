-- ChatPlace bilan sinxronlash: video endi Instagram mediaId bo'yicha saqlanadi
ALTER TABLE media_services ADD COLUMN cp_media_uuid TEXT;
ALTER TABLE media_services ADD COLUMN shortcode TEXT;
ALTER TABLE media_services ADD COLUMN caption TEXT;
CREATE INDEX IF NOT EXISTS idx_media_shortcode ON media_services(shortcode);

-- Har bir CRM xizmati uchun ChatPlace'da avtomatik yaratilgan bitta flow
CREATE TABLE IF NOT EXISTS service_flows (
    crm_service_id  INTEGER PRIMARY KEY,
    automation_id   TEXT NOT NULL,
    service_name    TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now'))
);
