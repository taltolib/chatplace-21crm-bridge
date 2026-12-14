"""Asosiy mantiq: murojaatni qabul qilish, xizmatni aniqlash, CRM'ga yuborish, qayta urinish."""
import hashlib
import logging
import threading
import time
from datetime import date, timedelta
from typing import Any, Dict, Optional, Tuple

from . import db, telegram
from .config import settings
from .crm import CRMError, crm
from .phone import mask_phone

log = logging.getLogger("chatplace-21crm.leads")

# ---------------- xizmatni aniqlash ----------------
def resolve_service(service_id: str, legacy_service: str) -> Tuple[Optional[int], str]:
    """(crm_service_id, label).

    1) Xizmat flow'lari (servis o'zi yaratgan) "service_id" yuboradi — video bo'yicha aniqlangan xizmat.
    2) Umumiy "obunachilar oqimi" flow'i mijoz yozgan xizmat nomini yuboradi — faqat aniq moslik.
    """
    if service_id.isdigit():
        sid = int(service_id)
        try:
            svc = crm.service_by_id(sid)
        except CRMError:
            return sid, ""  # CRM vaqtincha ishlamasa ham ID to'g'ri — lead navbatga tushadi
        if svc:
            return sid, svc.get("name") or ""
        log.warning("CRM'da yo'q service_id=%s keldi", sid)
    if legacy_service:
        try:
            sid = crm.find_service_by_name(legacy_service)
        except CRMError:
            sid = None
        return sid, legacy_service
    return None, ""


def assign_service(media_row_id: int, service_id: int, service_name: str, admin_id: Optional[int]) -> Optional[str]:
    """Videoni xizmatga biriktiradi va ChatPlace flow'larini yangilaydi. Xato bo'lsa matnini qaytaradi.

    Tartib muhim: ChatPlace bir post + so'zni ikki flow'da ruxsat bermaydi, shuning uchun video avval
    eski xizmat flow'idan olinadi, keyin yangisiga qo'shiladi. Xatoda oldingi holat tiklanadi.
    """
    from . import chatplace

    old = db.query("SELECT crm_service_id, service_name, status FROM media_services WHERE id=?", (media_row_id,))
    old_sid = old[0]["crm_service_id"] if old else None
    old_name = (old[0]["service_name"] or "") if old else ""
    old_status = old[0]["status"] if old else "pending"
    db.execute("UPDATE media_services SET crm_service_id=?, service_name=?, status='active', "
               "assigned_by=?, updated_at=datetime('now') WHERE id=?",
               (service_id, service_name, admin_id, media_row_id))
    if not chatplace.enabled():
        return "ChatPlace API sozlanmagan"
    moved = bool(old_sid) and old_sid != service_id and old_status == "active"
    try:
        if moved:
            chatplace.sync_service_flow(old_sid, old_name)
        chatplace.sync_service_flow(service_id, service_name)
    except Exception as e:
        log.error("ChatPlace flow yangilanmadi: %s", e)
        db.execute("UPDATE media_services SET crm_service_id=?, service_name=?, status=? WHERE id=?",
                   (old_sid, old[0]["service_name"] if old else None, old_status, media_row_id))
        if moved:
            try:
                chatplace.sync_service_flow(old_sid, old_name)  # video eski flow'ga qaytadi
            except Exception:
                log.exception("Eski flow tiklanmadi")
        return str(e)[:200]
    return None


# ---------------- qabul qilish ----------------
def idempotency_key(data: Dict[str, Any], phone: str) -> str:
    explicit = data.get("event_id")
    if explicit:
        return "id:" + str(explicit)
    # ChatPlace noyob ID bermaydi: bir kunda bir telefon + bir xizmat = bitta lead
    basis = (f"{phone}|{data.get('service_id') or ''}|{(data.get('service') or '').strip().lower()}|"
             f"{date.today().isoformat()}")
    return "h:" + hashlib.sha256(basis.encode()).hexdigest()[:32]


def accept(data: Dict[str, Any], phone: str) -> Dict[str, Any]:
    """Leadni bazaga yozadi (dublikat bo'lsa mavjudini qaytaradi) va darhol yuborishga urinadi."""
    key = idempotency_key(data, phone)

    existing = db.query("SELECT * FROM leads WHERE idempotency_key=?", (key,))
    if existing:
        log.info("Dublikat webhook: lead #%s", existing[0]["id"])
        return _result(existing[0], duplicate=True)

    service_id, label = resolve_service(data.get("service_id") or "", data.get("service") or "")
    cur = db.execute(
        "INSERT OR IGNORE INTO leads(idempotency_key, video_key, instagram_username, name, phone, "
        "crm_service_id, service_label, description, source, type, due_date) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (key, None, data.get("instagram") or "", data.get("name") or "", phone, service_id, label,
         data.get("description") or "", data.get("source") or "instagram", data.get("type") or "online",
         data.get("due_date") or ""))
    row = db.query("SELECT * FROM leads WHERE idempotency_key=?", (key,))[0]
    if not cur.rowcount:  # parallel kelgan dublikat
        return _result(row, duplicate=True)

    log.info("Yangi lead #%s phone=%s service_id=%s", row["id"], mask_phone(phone), service_id)
    send(row["id"])
    if service_id is None and not label:
        import html
        telegram.notify_admins(f"🆕 Xizmatsiz lead #{row['id']} (umumiy flow): "
                               f"@{html.escape(data.get('instagram') or '-')}, {html.escape(data.get('name') or '-')}, "
                               f"{html.escape(phone)}\nXizmat CRM'da qo'lda belgilanishi kerak.")
    return _result(db.query("SELECT * FROM leads WHERE id=?", (row["id"],))[0], duplicate=False)


def _result(row, duplicate: bool) -> Dict[str, Any]:
    return {
        "ok": True,
        "status": "sent" if row["status"] == "sent" else "queued",
        "duplicate": duplicate,
        "lead_id": row["crm_lead_id"],
        "client_id": row["crm_client_id"],
        "service_id": row["crm_service_id"],
    }


# ---------------- CRM'ga yuborish ----------------
def build_lead_payload(row) -> Dict[str, Any]:
    service_text = row["service_label"] or ("Xizmat aniqlanmagan" if row["crm_service_id"] is None else "")
    description = (
        f"Xizmat: {service_text}\n"
        f"Ism: {row['name']}\n"
        f"Telefon: {row['phone']}\n"
        f"Instagram: {row['instagram_username']}\n\n"
        f"Mijoz izohi:\n{row['description']}"
    )
    return {
        "client": row["crm_client_id"],
        "service": row["crm_service_id"],
        "title": row["service_label"] or "ChatPlace orqali yangi murojaat",
        "description": description,
        "due_date": row["due_date"] or (date.today() + timedelta(days=2)).isoformat(),
        "source": row["source"] or "instagram",
        "type": row["type"] or "online",
        "departments_json": [],
    }


def send(lead_id: int) -> bool:
    # "sending" ga o'tkazish — bir leadni ikki oqim bir vaqtda yubormasligi uchun
    cur = db.execute("UPDATE leads SET status='sending', updated_at=datetime('now') "
                     "WHERE id=? AND status='pending'", (lead_id,))
    if not cur.rowcount:
        return False
    row = db.query("SELECT * FROM leads WHERE id=?", (lead_id,))[0]
    try:
        client_id = row["crm_client_id"]
        if not client_id:
            client_id = crm.get_or_create_client(row["name"], row["phone"], row["instagram_username"])
            db.execute("UPDATE leads SET crm_client_id=? WHERE id=?", (client_id, lead_id))
            row = db.query("SELECT * FROM leads WHERE id=?", (lead_id,))[0]
        crm_lead_id = crm.create_lead(build_lead_payload(row))
    except CRMError as e:
        attempts = row["attempts"] + 1
        delay = min(settings.retry_base * (2 ** (attempts - 1)), settings.retry_max)
        final = (not e.retryable) or attempts >= settings.max_attempts
        db.execute("UPDATE leads SET status=?, attempts=?, next_attempt_at=?, last_error=?, "
                   "updated_at=datetime('now') WHERE id=?",
                   ("failed" if final else "pending", attempts, time.time() + delay, str(e), lead_id))
        db.log_event("crm", e.operation, e.status, f"lead #{lead_id}: {e}")
        log.warning("Lead #%s yuborilmadi (%s), urinish %s%s", lead_id, e, attempts,
                    " — FAILED" if final else f", {delay}s dan keyin qayta")
        if final:
            telegram.notify_admins(f"⚠️ Lead #{lead_id} CRM'ga yuborilmadi: {e}. Tekshirish kerak.")
        return False
    except Exception as e:  # kutilmagan xato — lead yo'qolmasin, navbatda qolsin
        db.execute("UPDATE leads SET status='pending', attempts=attempts+1, next_attempt_at=?, last_error=?, "
                   "updated_at=datetime('now') WHERE id=?", (time.time() + settings.retry_base, type(e).__name__, lead_id))
        log.exception("Lead #%s: kutilmagan xato", lead_id)
        return False

    db.execute("UPDATE leads SET status='sent', crm_lead_id=?, last_error=NULL, updated_at=datetime('now') "
               "WHERE id=?", (crm_lead_id, lead_id))
    log.info("Lead #%s CRM'ga yuborildi: crm_lead_id=%s", lead_id, crm_lead_id)
    return True


def retry_due() -> int:
    """Vaqti kelgan pending leadlarni yuboradi. Yuborilganlar sonini qaytaradi."""
    rows = db.query("SELECT id FROM leads WHERE status='pending' AND next_attempt_at<=? ORDER BY id LIMIT 50",
                    (time.time(),))
    return sum(1 for r in rows if send(r["id"]))


def recover_stuck() -> None:
    """Jarayon 'sending' paytida uzilgan bo'lsa — qayta navbatga."""
    db.execute("UPDATE leads SET status='pending' WHERE status='sending' AND updated_at < datetime('now','-5 minutes')")


class RetryWorker(threading.Thread):
    def __init__(self):
        super().__init__(name="crm-retry-worker", daemon=True)
        self.stop_event = threading.Event()

    def run(self):
        recover_stuck()
        while not self.stop_event.wait(settings.worker_interval):
            try:
                recover_stuck()
                n = retry_due()
                if n:
                    log.info("Navbatdan %s ta lead CRM'ga yuborildi", n)
            except Exception:
                log.exception("Retry worker xatosi")
