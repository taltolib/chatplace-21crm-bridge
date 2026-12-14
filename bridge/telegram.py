"""Admin Telegram bot: yangi video haqida xabar va unga xizmat biriktirish.

Ishlash tartibi:
  1. Yangi video kelsa (yoki admin botga Instagram havolasini yuborsa) bot:
     "Xizmat nomidan bir qismini yozing" deydi.
  2. Admin masalan "kredit" deb yozadi -> bot mos xizmatlarni tugma qilib chiqaradi.
  3. Tugma bosilsa video shu xizmatga biriktiriladi; keyingi leadlar shu xizmat bilan tushadi.
Bot faqat TELEGRAM_ADMIN_CHAT_IDS dagi foydalanuvchilarga javob beradi.
Token hech qachon logga yozilmaydi (requests xato matnida URL bo'ladi, shuning uchun faqat xato turi yoziladi).
"""
import html
import logging
import re
import threading
from typing import Any, Dict, List, Optional

import requests

from . import db
from .config import settings

log = logging.getLogger("chatplace-21crm.telegram")
_session = requests.Session()


def enabled() -> bool:
    return bool(settings.telegram_token)


def _api(method: str, payload: Dict[str, Any], timeout: int = 15) -> Optional[Dict[str, Any]]:
    if not enabled():
        return None
    try:
        r = _session.post(f"https://api.telegram.org/bot{settings.telegram_token}/{method}",
                          json=payload, timeout=timeout)
        data = r.json()
    except (requests.RequestException, ValueError) as e:
        log.warning("Telegram %s: %s", method, type(e).__name__)
        db.log_event("telegram", method, None, type(e).__name__)
        return None
    if not data.get("ok"):
        log.warning("Telegram %s: %s", method, data.get("description"))
        db.log_event("telegram", method, data.get("error_code"), str(data.get("description")))
        return None
    return data.get("result")


def send(chat_id: int, text: str, buttons: Optional[List[List[Dict[str, str]]]] = None) -> None:
    payload: Dict[str, Any] = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
                               "disable_web_page_preview": True}
    if buttons:
        payload["reply_markup"] = {"inline_keyboard": buttons}
    _api("sendMessage", payload)


def notify_admins(text: str, buttons=None) -> None:
    for chat_id in settings.telegram_admin_ids:
        send(chat_id, text, buttons)


def _set_awaiting(chat_id: int, media_row_id: int) -> None:
    db.execute("INSERT OR REPLACE INTO kv(key, value) VALUES (?,?)", (f"await:{chat_id}", str(media_row_id)))


_WORD_RE = re.compile(r"[a-zA-Zа-яА-ЯёЁʻʼ‘’'`ğ]+")
_STOP = {"xizmatlar", "markazi", "sizga", "yordam", "beradi", "batafsil", "ma'lumot", "malumot", "uchun",
         "bizning", "online", "orqali", "manzillar", "ijtimoiy", "tarmoqlarimiz", "olmoqchimisiz", "kerakmi"}


def _suggestions(caption: str, limit: int = 6) -> List[Dict[str, Any]]:
    """Video matnidagi so'zlar bo'yicha CRM xizmatlaridan taxminiy tavsiyalar (admin baribir o'zi tanlaydi)."""
    from .crm import CRMError, crm
    words = {w.lower().strip("'`‘’ʻʼ") for w in _WORD_RE.findall(caption or "")}
    words = [w for w in words if len(w) >= 5 and w not in _STOP]
    if not words:
        return []
    try:
        services = crm.get_services()
    except CRMError:
        return []
    scored = []
    for s in services:
        name = str(s.get("name") or "").lower()
        score = sum(1 for w in words if w[:6] in name)
        if score:
            scored.append((score, s))
    scored.sort(key=lambda x: -x[0])
    return [s for _, s in scored[:limit]]


def _service_buttons(media_row_id, services) -> List[List[Dict[str, str]]]:
    return [[{"text": f"{s.get('name')} (ID {s.get('id')})"[:60],
              "callback_data": f"svc:{media_row_id}:{s.get('id')}"}] for s in services]


def notify_new_video(media_row_id: int) -> None:
    row = db.query("SELECT permalink, video_key, caption FROM media_services WHERE id=?", (media_row_id,))
    if not row:
        return
    row = row[0]
    if not enabled():
        log.warning("Telegram sozlanmagan — yangi video %s haqida xabar yuborilmadi", row["video_key"])
        return
    link = html.escape(row["permalink"] or row["video_key"])
    caption = html.escape((row["caption"] or "").strip()[:300])
    suggested = _suggestions(row["caption"] or "")
    for chat_id in settings.telegram_admin_ids:
        _set_awaiting(chat_id, media_row_id)
        send(chat_id, f"🎬 <b>Yangi video</b>: {link}\n\n<i>{caption}</i>\n\n"
                      + ("Tavsiya etilgan xizmatlar quyida. " if suggested else "")
                      + "Yoki xizmat nomidan bir qismini yozing (masalan: <i>kredit</i>).",
             _service_buttons(media_row_id, suggested) or None)


# ---------------- kiruvchi xabarlarni qayta ishlash ----------------
def _video_list_text() -> str:
    rows = db.query("SELECT video_key, permalink, service_name, status FROM media_services "
                    "WHERE status IN ('active','pending') ORDER BY id DESC LIMIT 20")
    if not rows:
        return "Xizmatga biriktirilgan video hali yo'q. Instagram post havolasini yuboring."
    lines = [f"{'✅' if r['status'] == 'active' else '⏳'} {html.escape(r['permalink'] or r['video_key'])} — "
             f"{html.escape(r['service_name'] or 'xizmat tanlanmagan')}" for r in rows]
    return "<b>Oxirgi videolar:</b>\n" + "\n".join(lines)


HELP_TEXT = (
    "<b>Buyruqlar</b>\n"
    "• Instagram post havolasini yuboring — unga xizmat biriktiraman\n"
    "• /oxirgi 5 — oxirgi 5 ta post (1–20), har biriga xizmat biriktirish\n"
    "• /matn — flow'ning birinchi xabarini o'zgartirish\n"
    "• /videos — xizmatga biriktirilgan videolar\n"
    "• /bekor — joriy amalni bekor qilish")


def _post_card(row) -> str:
    caption = html.escape(" ".join((row["caption"] or "").split())[:150])
    service = html.escape(row["service_name"]) if row["service_name"] else "xizmat tanlanmagan"
    mark = "✅" if row["status"] == "active" else "⏳"
    return f"{mark} {html.escape(row['permalink'] or '')}\n<i>{caption}</i>\nXizmat: <b>{service}</b>"


def _ask_service(chat_id: int, media_row_id: int) -> None:
    row = db.query("SELECT permalink, service_name, caption FROM media_services WHERE id=?", (media_row_id,))
    if not row:
        send(chat_id, "Video topilmadi.")
        return
    row = row[0]
    _set_awaiting(chat_id, media_row_id)
    current = f"\nHozirgi xizmat: <b>{html.escape(row['service_name'])}</b>" if row["service_name"] else ""
    send(chat_id, f"🎬 {html.escape(row['permalink'] or '')}{current}\nXizmat nomidan bir qismini yozing.",
         _service_buttons(media_row_id, _suggestions(row["caption"] or "")) or None)


def _welcome_menu(chat_id: int) -> None:
    from . import chatplace
    flows = db.query("SELECT crm_service_id, service_name, welcome_text FROM service_flows ORDER BY service_name")
    buttons = [[{"text": "Umumiy matn (barcha flow'lar)", "callback_data": "wtxt:0"}]]
    buttons += [[{"text": (f"{'✏️ ' if f['welcome_text'] else ''}{f['service_name'] or f['crm_service_id']}")[:60],
                  "callback_data": f"wtxt:{f['crm_service_id']}"}] for f in flows]
    send(chat_id, "<b>Hozirgi umumiy birinchi xabar:</b>\n\n" + html.escape(chatplace.welcome_text()) +
         "\n\nQaysi birini o'zgartiramiz? (✏️ — o'z matni bor xizmat)", buttons)


def handle_update(update: Dict[str, Any]) -> None:
    from . import chatplace
    from .crm import CRMError, crm
    from .leads import assign_service

    if "callback_query" in update:
        cq = update["callback_query"]
        chat_id = cq["from"]["id"]
        _api("answerCallbackQuery", {"callback_query_id": cq["id"]})
        if chat_id not in settings.telegram_admin_ids:
            return
        parts = str(cq.get("data", "")).split(":")
        if len(parts) == 2 and parts[0] == "pick" and parts[1].isdigit():   # /oxirgi ro'yxatidan post tanlandi
            _ask_service(chat_id, int(parts[1]))
            return
        if len(parts) == 2 and parts[0] == "man" and parts[1].isdigit():    # CRM'da yo'q, qo'lda yozilgan nom
            media_row_id = int(parts[1])
            pending = db.query("SELECT value FROM kv WHERE key=?", (f"manual:{chat_id}",))
            if not pending:
                send(chat_id, "Nom topilmadi, xizmat nomini qaytadan yozing.")
                return
            name = pending[0]["value"]
            db.execute("INSERT OR IGNORE INTO custom_services(name) VALUES (?)", (name,))
            key = -db.query("SELECT id FROM custom_services WHERE name=?", (name,))[0]["id"]
            row = db.query("SELECT permalink, video_key FROM media_services WHERE id=?", (media_row_id,))
            if not row:
                send(chat_id, "Video topilmadi.")
                return
            link = html.escape(row[0]["permalink"] or row[0]["video_key"])
            err = assign_service(media_row_id, key, name, chat_id)
            if err:
                send(chat_id, f"❌ {link}\nChatPlace flow yangilanmadi: {html.escape(err)}\nQayta urinib ko'ring.")
                return
            db.execute("DELETE FROM kv WHERE key IN (?,?)", (f"await:{chat_id}", f"manual:{chat_id}"))
            send(chat_id, f"✅ {link}\nXizmat (qo'lda): <b>{html.escape(name)}</b>\n"
                          f"CRM'da bunday xizmat yo'q — lead shu nom bilan, xizmat ID'siz tushadi.")
            return
        if len(parts) == 2 and parts[0] == "wtxt" and parts[1].lstrip("-").isdigit():   # /matn: qaysi matn
            sid = int(parts[1])
            db.execute("INSERT OR REPLACE INTO kv(key, value) VALUES (?,?)", (f"await_text:{chat_id}", str(sid)))
            target = "umumiy matn" if sid == 0 else (f"xizmat ID {sid}" if sid > 0 else "qo'lda yozilgan xizmat")
            send(chat_id, f"<b>{target}</b> — hozirgi matn:\n\n{html.escape(chatplace.welcome_text(sid or None))}\n\n"
                          f"Yangi matnni yuboring (maks. {chatplace.WELCOME_MAX} belgi).\n"
                          "<code>{{ firstName }}</code> — mijoz ismi o'rniga qo'yiladi.\n"
                          "Matnda telefon so'ralmasa, oxiriga «📞 Telefon raqamingizni yozing» qo'shiladi.\n"
                          "Bekor qilish: /bekor")
            return
        if len(parts) == 3 and parts[0] == "svc" and parts[1].isdigit() and parts[2].isdigit():
            media_row_id, service_id = int(parts[1]), int(parts[2])
            try:
                svc = crm.service_by_id(service_id)
            except CRMError:
                send(chat_id, "CRM bilan aloqa yo'q, keyinroq urinib ko'ring.")
                return
            if not svc:
                send(chat_id, "Bu xizmat CRM'da topilmadi.")
                return
            row = db.query("SELECT permalink, video_key FROM media_services WHERE id=?", (media_row_id,))
            if not row:
                send(chat_id, "Video topilmadi.")
                return
            link = html.escape(row[0]["permalink"] or row[0]["video_key"])
            err = assign_service(media_row_id, service_id, svc.get("name") or "", chat_id)
            if err:
                send(chat_id, f"❌ {link}\nChatPlace flow yangilanmadi: {html.escape(err)}\nQayta tanlab ko'ring.")
                return
            db.execute("DELETE FROM kv WHERE key=?", (f"await:{chat_id}",))
            send(chat_id, f"✅ {link}\nXizmat: <b>{html.escape(svc.get('name') or '')}</b> (ID {service_id})\n"
                          f"Endi bu videoga '+' yozganlar shu xizmat bilan CRM'ga tushadi.")
        return

    msg = update.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    text = (msg.get("text") or "").strip()
    if not chat_id or not text:
        return
    if chat_id not in settings.telegram_admin_ids:
        # Admin ID ni bilib olish uchun: bu raqamni .env dagi TELEGRAM_ADMIN_CHAT_IDS ga yozing
        send(chat_id, f"Sizning chat ID: <code>{chat_id}</code>\nAdmin bo'lish uchun uni sozlamaga qo'shish kerak.")
        return

    cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
    if cmd in ("/start", "/help"):
        send(chat_id, HELP_TEXT)
        return
    if cmd == "/bekor":
        db.execute("DELETE FROM kv WHERE key IN (?,?)", (f"await:{chat_id}", f"await_text:{chat_id}"))
        send(chat_id, "Bekor qilindi.")
        return
    if cmd == "/videos":
        send(chat_id, _video_list_text())
        return
    if cmd == "/oxirgi":
        arg = text.split()[1] if len(text.split()) > 1 else "5"
        n = max(1, min(int(arg), 20)) if arg.isdigit() else 5
        try:
            rows = chatplace.recent_media(n)
        except Exception:
            send(chat_id, "ChatPlace bilan aloqa yo'q, keyinroq urinib ko'ring.")
            return
        if not rows:
            send(chat_id, "Postlar topilmadi.")
            return
        send(chat_id, f"Oxirgi {len(rows)} ta post. Xizmat biriktirish uchun tugmani bosing:")
        for r in rows:
            send(chat_id, _post_card(r), [[{"text": "🔧 Xizmat tanlash", "callback_data": f"pick:{r['id']}"}]])
        return
    if cmd == "/matn":
        _welcome_menu(chat_id)
        return
    if cmd:
        send(chat_id, HELP_TEXT)
        return

    # /matn dan keyin yuborilgan yangi matn
    await_text = db.query("SELECT value FROM kv WHERE key=?", (f"await_text:{chat_id}",))
    if await_text:
        sid = int(await_text[0]["value"])  # manfiy = qo'lda yozilgan xizmat
        raw = msg.get("text") or ""
        try:
            result = chatplace.set_welcome(sid or None, raw)
        except ValueError as e:
            send(chat_id, f"❌ {html.escape(str(e))}. Qaytadan yuboring yoki /bekor.")
            return
        db.execute("DELETE FROM kv WHERE key=?", (f"await_text:{chat_id}",))
        note = (f"\n⚠️ Xatolar: {html.escape('; '.join(result['errors'])[:500])}" if result["errors"] else "")
        scope = "Umumiy matn saqlandi (yangi flow'lar ham shu matn bilan yaratiladi)." if not sid \
            else f"Xizmat ID {sid} uchun matn saqlandi."
        send(chat_id, f"✅ {scope}\nChatPlace'da yangilangan flow'lar: {result['updated']}{note}")
        return

    if chatplace.shortcode_of(text):  # admin video havolasini yubordi -> xizmat biriktirish/o'zgartirish
        try:
            media_row_id = chatplace.find_media_by_link(text)
        except Exception:
            send(chat_id, "ChatPlace bilan aloqa yo'q, keyinroq urinib ko'ring.")
            return
        if not media_row_id:
            send(chat_id, "Bu post akkauntda topilmadi (ChatPlace ro'yxatida yo'q).")
            return
        _ask_service(chat_id, media_row_id)
        return

    awaiting = db.query("SELECT value FROM kv WHERE key=?", (f"await:{chat_id}",))
    if not awaiting:
        send(chat_id, "Avval post havolasini yuboring yoki /oxirgi buyrug'idan foydalaning. /help")
        return
    try:
        found = crm.search_services(text, limit=10)
    except CRMError:
        send(chat_id, "CRM bilan aloqa yo'q, keyinroq urinib ko'ring.")
        return
    media_row_id = awaiting[0]["value"]
    manual_name = " ".join(text.split())[:100]
    db.execute("INSERT OR REPLACE INTO kv(key, value) VALUES (?,?)", (f"manual:{chat_id}", manual_name))
    manual_btn = [[{"text": f"✍️ «{manual_name}» nomi bilan saqlash"[:60], "callback_data": f"man:{media_row_id}"}]]
    if not found:
        send(chat_id, "CRM'da mos xizmat topilmadi. Boshqa so'z bilan qidiring yoki yozganingizni "
                      "xizmat nomi sifatida saqlang:", manual_btn)
        return
    send(chat_id, "Xizmatni tanlang (yoki yozganingizni qo'lda saqlang):",
         _service_buttons(media_row_id, found) + manual_btn)


class TelegramPoller(threading.Thread):
    """getUpdates orqali long-polling (ochiq URL yoki webhook kerak emas)."""

    def __init__(self):
        super().__init__(name="telegram-poller", daemon=True)
        self.stop_event = threading.Event()

    def run(self):
        row = db.query("SELECT value FROM kv WHERE key='tg_offset'")
        offset = int(row[0]["value"]) if row else 0
        while not self.stop_event.is_set():
            updates = _api("getUpdates", {"offset": offset, "timeout": 25,
                                          "allowed_updates": ["message", "callback_query"]}, timeout=35)
            if updates is None:
                self.stop_event.wait(10)
                continue
            for upd in updates:
                offset = upd["update_id"] + 1
                db.execute("INSERT OR REPLACE INTO kv(key, value) VALUES ('tg_offset', ?)", (str(offset),))
                try:
                    handle_update(upd)
                except Exception:
                    log.exception("Telegram update xatosi")
