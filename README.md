# ChatPlace -> 21CRM Bridge

Instagram videoga `+` yozilsa — lead CRM'ga **shu videoning xizmati** bilan tushadi.
Har bir video uchun qo'lda flow ochish kerak emas.

## Qanday ishlaydi
1. Servis har 5 daqiqada ChatPlace API orqali akkauntdagi postlarni tekshiradi.
2. Yangi video chiqsa — Telegram admin botga xabar keladi (havola, matn, tavsiya etilgan xizmatlar).
3. Admin xizmatni tanlaydi (tugma yoki xizmat nomidan bir qismini yozib).
4. Servis ChatPlace'da shu xizmat uchun **bitta** flow yaratadi (`CRM: <xizmat>`) yoki mavjudiga videoni qo'shadi.
   Flow: salom -> ism -> telefon (ChatPlace tekshiradi, 3 marta qayta so'raydi) -> CRM -> rahmat.
5. Mijoz `+` yozadi -> flow `service_id` va `{{ username }}` bilan webhook'ga yuboradi -> CRM'ga lead.

Sinovda tasdiqlangan: videoga bog'langan flow umumiy "obunachilar oqimi"dan ustun turadi
va boshqa videolarga ta'sir qilmaydi. Xizmat biriktirilmagan videolar umumiy flow'da qoladi.
Birinchi ishga tushishda mavjud postlar "legacy" bo'ladi (xabar yuborilmaydi); ularga xizmat
biriktirish uchun botga post havolasini yuboring.

**Muhim:** ChatPlace'da `mediaIds=[]` "barcha postlar" degani. Servis bo'sh ro'yxat yubormaydi —
xizmat flow'ida video qolmasa flow pauza qilinadi.

## Telegram bot
- Post havolasini yuborish — xizmat biriktirish / o'zgartirish
- `/oxirgi 5` — oxirgi N ta post (1–20), har biri ostida "Xizmat tanlash" tugmasi
- `/matn` — flow'ning birinchi xabarini o'zgartirish: umumiy (barcha flow'lar va keyingi yangilari)
  yoki bitta xizmat uchun alohida. `{{ firstName }}` — mijoz ismi. Maks. 1000 belgi.
  "Boshlash ⚡" tugmasi saqlanib qoladi (haqiqiy ChatPlace'da tekshirilgan).
- `/videos` — xizmatga biriktirilgan videolar
- `/bekor` — joriy amalni bekor qilish
- Admin bo'lmagan foydalanuvchiga bot uning chat ID'sini aytadi (`TELEGRAM_ADMIN_CHAT_IDS` uchun)

## Webhook javoblari (`POST /webhook/chatplace`)
- `200 {"ok":true,"status":"sent"|"queued","lead_id":..,"client_id":..,"service_id":..,"duplicate":false}`
- `400 invalid_phone` (adminga Telegram xabari ham boradi), `phone_required`, `invalid_input`, `invalid_body`
- `401 unauthorized` (`WEBHOOK_SECRET` berilgan bo'lsa)

## Ishonchlilik
- Har bir lead `data/bridge.db` (SQLite) ga yoziladi; CRM ishlamasa navbatda qoladi va avtomatik yuboriladi.
- Bir xil so'rov qayta kelsa dublikat yaratilmaydi; CRM'da mijoz telefon bo'yicha qidiriladi.
- CRM / ChatPlace / Telegram xatolari `event_log` jadvaliga yoziladi.
- Zaxira: `scripts/backup_db.sh` (cron, 14 kun).

## Sozlash
`.env.example` ga qarang: CRM, `CHATPLACE_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ADMIN_CHAT_IDS`.

## Test
```bash
cd tests && ../.venv/bin/python -m pytest -q
```
CRM, Telegram va ChatPlace mock qilingan — haqiqiy so'rov ketmaydi.

## Servis
`sudo systemctl restart chatplace-21crm` — loglar: `journalctl -u chatplace-21crm -f`
