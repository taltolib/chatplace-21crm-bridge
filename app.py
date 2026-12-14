"""Kirish nuqtasi. systemd: `uvicorn app:app` — o'zgarmagan.

Barcha mantiq bridge/ paketida:
  bridge/web.py       — /health, /webhook/chatplace
  bridge/leads.py     — xizmatni aniqlash, navbat, qayta yuborish
  bridge/crm.py       — 21CRM API
  bridge/telegram.py  — admin bot (video -> xizmat)
  bridge/phone.py     — telefon tekshiruvi
  bridge/db.py        — SQLite + migratsiyalar
"""
from bridge.web import app  # noqa: F401
