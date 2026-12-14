"""Sozlamalar .env (systemd EnvironmentFile) dan o'qiladi."""
import os
from dataclasses import dataclass, field
from typing import FrozenSet


def _ids(raw: str) -> FrozenSet[int]:
    out = set()
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            out.add(int(part))
    return frozenset(out)


@dataclass
class Settings:
    # CRM sozlamalari avvalgi app.py dagidek o'qiladi (ishlab turgan holatni buzmaslik uchun)
    crm_base_url: str = field(default_factory=lambda: os.getenv("CRM_BASE_URL", "https://crm-api.asr21.uz").rstrip("/"))
    crm_username: str = field(default_factory=lambda: os.getenv("CRM_USERNAME", ""))
    crm_password: str = field(default_factory=lambda: os.getenv("CRM_PASSWORD", ""))
    crm_ip_add: str = field(default_factory=lambda: os.getenv("CRM_IP_ADD", ""))
    crm_timeout: int = field(default_factory=lambda: int(os.getenv("CRM_TIMEOUT", "30")))
    token_ttl: int = field(default_factory=lambda: int(os.getenv("CRM_TOKEN_TTL", "1800")))
    services_ttl: int = field(default_factory=lambda: int(os.getenv("CRM_SERVICES_TTL", "600")))

    webhook_secret: str = field(default_factory=lambda: os.getenv("WEBHOOK_SECRET", ""))

    db_path: str = field(default_factory=lambda: os.getenv(
        "DB_PATH", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "bridge.db")))

    # Qayta urinish: 30s, 60s, 120s ... maksimal 1 soat; 100 urinishdan keyin "failed"
    retry_base: int = field(default_factory=lambda: int(os.getenv("RETRY_BASE_SECONDS", "30")))
    retry_max: int = field(default_factory=lambda: int(os.getenv("RETRY_MAX_SECONDS", "3600")))
    max_attempts: int = field(default_factory=lambda: int(os.getenv("RETRY_MAX_ATTEMPTS", "100")))
    worker_interval: int = field(default_factory=lambda: int(os.getenv("WORKER_INTERVAL_SECONDS", "15")))
    run_workers: bool = field(default_factory=lambda: os.getenv("RUN_WORKERS", "1") == "1")

    chatplace_api_key: str = field(default_factory=lambda: os.getenv("CHATPLACE_API_KEY", "").strip().strip('"'))
    chatplace_bot_id: str = field(default_factory=lambda: os.getenv("CHATPLACE_BOT_ID", "019ff037-022c-735a-9a31-a75753b0d579"))
    # "obunachilar oqimi" flow'idagi mavjud o'zgaruvchilar (name, phone)
    chatplace_name_var: str = field(default_factory=lambda: os.getenv("CHATPLACE_NAME_VAR", "019ff049-6b5a-708d-9159-4f6b7e18a4fb"))
    # Mijoz yozgan raqam shu o'zgaruvchiga saqlanadi. Nomi tizimdagi "phone" bilan to'qnashmasligi shart:
    # aks holda {{ phone }} mijoz kartochkasidagi ESKI raqamni beradi (sinovda aniqlangan).
    chatplace_phone_var: str = field(default_factory=lambda: os.getenv("CHATPLACE_PHONE_VAR", "crm_phone"))
    public_webhook_url: str = field(default_factory=lambda: os.getenv("PUBLIC_WEBHOOK_URL", "https://insta.asr21call-ai.uz/webhook/chatplace"))
    media_sync_interval: int = field(default_factory=lambda: int(os.getenv("MEDIA_SYNC_SECONDS", "300")))

    telegram_token: str = field(default_factory=lambda: os.getenv("TELEGRAM_BOT_TOKEN", "").strip())
    telegram_admin_ids: FrozenSet[int] = field(default_factory=lambda: _ids(os.getenv("TELEGRAM_ADMIN_CHAT_IDS", "")))


settings = Settings()
