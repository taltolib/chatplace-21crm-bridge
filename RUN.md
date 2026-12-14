# RUN.md — chatplace-21crm-bridge

## Loyiha
Instagram videosiga `+` yozgan mijozni ChatPlace webhook orqali 21CRM ga lead qilib yuboradigan servis (FastAPI + SQLite). Admin Telegram bot orqali video -> xizmat bog'laydi.

## Talablar
- Python 3.12+ (VM da 3.14 bilan tekshirildi), `python3-venv`
- Tashqi servislar (ixtiyoriy, sinovda shart emas): 21CRM API, ChatPlace API, Telegram bot

## Sozlash
`cp .env.example .env`, keyin tahrirlang (maxfiy qiymatlarni Git ga qo'shmang):

| O'zgaruvchi | Nima uchun | Qayerdan |
|---|---|---|
| `CRM_BASE_URL`, `CRM_USERNAME`, `CRM_PASSWORD`, `CRM_IP_ADD` | 21CRM API ga ulanish | CRM administratoridan |
| `WEBHOOK_SECRET` | webhook so'rovlarini tekshirish (bo'sh = o'chiq) | o'zingiz yarating |
| `HOST`, `PORT` | servis manzili (sukut 0.0.0.0:8080) | sizga ajratilgan port diapazoni |
| `TELEGRAM_BOT_TOKEN` | admin bot | @BotFather |
| `TELEGRAM_ADMIN_CHAT_IDS` | botdan foydalanuvchi adminlar | botga yozing — u ID ni aytadi |
| `CHATPLACE_API_KEY` | postlarni kuzatish, flow yaratish | ChatPlace kabineti |

SQLite bazasi avtomatik yaratiladi: `data/bridge.db`.

## Ishga tushirish
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
./start.sh            # .env ni yuklaydi va uvicorn app:app ni ishga tushiradi
```

## Tekshirish
```bash
curl http://127.0.0.1:$PORT/health      # {"ok":true,"service":"chatplace-21crm-bridge"}
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q          # 46 passed
```

## To'xtatish
`Ctrl+C` (yoki `kill <pid>`). Tozalash: `rm -rf .venv` (ma'lumotlar `data/` da qoladi).

## Ma'lum muammolar
- `python-multipart` requirements.txt da yo'q edi -> form-data webhook 400 qaytarardi. Qo'shildi.
- VM dagi `curl` snap-versiyasi /data ostidagi home bilan ishlamaydi — `python3 -c "import urllib.request..."` dan foydalaning.
