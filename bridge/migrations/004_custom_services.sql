-- CRM ro'yxatida yo'q, admin botda qo'lda yozgan xizmat nomlari.
-- Flow kaliti sifatida manfiy ID ishlatiladi: service_flows.crm_service_id = -custom_services.id
CREATE TABLE IF NOT EXISTS custom_services (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
