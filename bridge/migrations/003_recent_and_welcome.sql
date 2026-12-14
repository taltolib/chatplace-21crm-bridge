-- Post joylangan vaqt (oxirgi N postni ko'rsatish uchun)
ALTER TABLE media_services ADD COLUMN media_ts INTEGER;
CREATE INDEX IF NOT EXISTS idx_media_ts ON media_services(media_ts);

-- Xizmat flow'ining birinchi xabari: ChatPlace'dagi blok ID va (ixtiyoriy) shu xizmat uchun alohida matn
ALTER TABLE service_flows ADD COLUMN start_message_id TEXT;
ALTER TABLE service_flows ADD COLUMN welcome_text TEXT;
