"""ChatPlace API (MCP, https://mcp.chatplace.io/mcp) bilan ishlash.

Vazifalar:
  * Instagram postlar ro'yxatini sinxronlash (yangi video -> Telegram adminga xabar).
  * Har bir CRM xizmati uchun bitta flow yaratish va unga videolarni bog'lash
    (automations_triggers_set mediaIds). Sinov bilan tasdiqlangan: postga bog'langan
    flow umumiy "obunachilar oqimi" flow'idan ustun turadi, boshqa postlarga ta'sir qilmaydi.

Muhim xavfsizlik qoidasi: mediaIds=[] ChatPlace'da "BARCHA postlar" degani.
Shuning uchun bo'sh ro'yxat hech qachon yuborilmaydi — o'rniga flow pauza qilinadi.
"""
import json
import logging
import re
import threading
from typing import Any, Dict, List, Optional

import requests

from . import db
from .config import settings

log = logging.getLogger("chatplace-21crm.chatplace")

MCP_URL = "https://mcp.chatplace.io/mcp"

# Umumiy flow'dagi comment trigger so'zlari (bog'langan videoda ham xuddi shunday javob bo'lsin)
TRIGGER_WORDS = ["+", "++", "+++", "++++", "+++++", "++++++", "+++++++", "++++++++", "+++++++++",
                 "++++++++++", "+++++++++++"]


DEFAULT_WELCOME = "Assalomu alaykum {{ firstName }}! 21 ASR ga xush kelibsiz."
# Birinchi xabar oxiriga doim qo'shiladi: tugma yo'q, mijoz raqamini javob qilib yozadi
PHONE_PROMPT = "📞 Telefon raqamingizni yozing (masalan: 90 123 45 67)"


def first_message(welcome: str) -> str:
    """Matnda telefon so'rovi bo'lmasa — oxiriga qo'shiladi (aks holda mijoz nima yozishni bilmaydi)."""
    welcome = welcome.strip()
    if re.search(r"telefon|raqam|номер|телефон", welcome, re.IGNORECASE):
        return welcome
    return f"{welcome}\n\n{PHONE_PROMPT}"
WELCOME_MAX = 1000  # Instagram xabar limiti


class ChatPlaceError(Exception):
    pass


def enabled() -> bool:
    return bool(settings.chatplace_api_key and settings.chatplace_bot_id)


class _Client:
    def __init__(self):
        self._lock = threading.Lock()
        self._session = requests.Session()
        self._sid: Optional[str] = None

    def _headers(self) -> Dict[str, str]:
        h = {"Authorization": f"Bearer {settings.chatplace_api_key}", "Content-Type": "application/json",
             "Accept": "application/json, text/event-stream"}
        if self._sid:
            h["Mcp-Session-Id"] = self._sid
        return h

    @staticmethod
    def _parse(r: requests.Response) -> Dict[str, Any]:
        if "text/event-stream" in r.headers.get("content-type", ""):
            for line in r.text.splitlines():
                if line.startswith("data:"):
                    return json.loads(line[5:])
            raise ValueError("bo'sh SSE javob")
        return r.json()

    def _init(self) -> None:
        self._sid = None
        r = self._session.post(MCP_URL, headers=self._headers(), timeout=30, json={
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "crm-bridge", "version": "1.0"}}})
        if r.status_code != 200:
            raise ChatPlaceError(f"initialize status={r.status_code}")
        self._sid = r.headers.get("mcp-session-id")
        self._session.post(MCP_URL, headers=self._headers(), timeout=30,
                           json={"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call(self, tool: str, **arguments) -> Any:
        with self._lock:
            for attempt in (1, 2):
                try:
                    if self._sid is None or attempt == 2:
                        self._init()
                    r = self._session.post(MCP_URL, headers=self._headers(), timeout=60, json={
                        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                        "params": {"name": tool, "arguments": arguments}})
                    if r.status_code in (400, 401, 404) and attempt == 1:
                        continue  # sessiya eskirgan bo'lishi mumkin
                    data = self._parse(r)
                except (requests.RequestException, ValueError) as e:
                    if attempt == 1:
                        continue
                    db.log_event("chatplace", tool, None, type(e).__name__)
                    raise ChatPlaceError(f"{tool}: {type(e).__name__}") from None
                if "error" in data:
                    msg = str(data["error"].get("message", data["error"]))[:300]
                    db.log_event("chatplace", tool, None, msg)
                    raise ChatPlaceError(f"{tool}: {msg}")
                res = data.get("result", {})
                text = "".join(c.get("text", "") for c in res.get("content", []))
                if res.get("isError"):
                    db.log_event("chatplace", tool, None, text[:300])
                    raise ChatPlaceError(f"{tool}: {text[:300]}")
                if res.get("structuredContent") is not None:
                    return res["structuredContent"]
                try:
                    return json.loads(text)
                except ValueError:
                    return text
            raise ChatPlaceError(f"{tool}: sessiya ochilmadi")


client = _Client()


def _items(data: Any) -> List[Dict[str, Any]]:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in ("items", "data", "results", "media"):
            if isinstance(data.get(k), list):
                return data[k]
    return []


# ---------------- postlarni sinxronlash ----------------
_SHORTCODE_RE = re.compile(r"instagram\.com/(?:[A-Za-z0-9_.]+/)?(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)")


def shortcode_of(url: str) -> Optional[str]:
    m = _SHORTCODE_RE.search(url or "")
    return m.group(1) if m else None


def sync_media() -> List[int]:
    """ChatPlace'dan postlar ro'yxatini oladi. Yangi qo'shilgan videolar qatorlari ID'sini qaytaradi.

    Birinchi ishga tushishda mavjud postlar 'legacy' bo'lib yoziladi (ular haqida xabar yuborilmaydi,
    ular umumiy flow'da qolaveradi).
    """
    from . import telegram

    media = _items(client.call("automations_triggers_list_instagram_media", botId=settings.chatplace_bot_id))
    seeded = bool(db.query("SELECT 1 FROM kv WHERE key='media_seeded'"))
    new_rows: List[int] = []
    for m in media:
        key = str(m.get("mediaId") or "")
        if not key:
            continue
        ts = int(m["timestamp"]) if str(m.get("timestamp") or "").isdigit() else None
        exists = db.query("SELECT id, cp_media_uuid, media_ts FROM media_services WHERE video_key=?", (key,))
        if exists:
            if (not exists[0]["cp_media_uuid"] and m.get("id")) or (exists[0]["media_ts"] is None and ts):
                db.execute("UPDATE media_services SET cp_media_uuid=COALESCE(cp_media_uuid, ?), "
                           "media_ts=COALESCE(media_ts, ?) WHERE id=?", (m.get("id"), ts, exists[0]["id"]))
            continue
        status = "pending" if seeded else "legacy"
        cur = db.execute(
            "INSERT OR IGNORE INTO media_services(video_key, permalink, shortcode, caption, cp_media_uuid, status, "
            "media_ts) VALUES (?,?,?,?,?,?,?)",
            (key, m.get("permalink"), shortcode_of(m.get("permalink") or ""), (m.get("caption") or "")[:1000],
             m.get("id"), status, ts))
        if cur.rowcount and seeded:
            new_rows.append(cur.lastrowid)
    if not seeded:
        db.execute("INSERT OR REPLACE INTO kv(key, value) VALUES ('media_seeded', datetime('now'))")
        log.info("Postlar birinchi marta yozildi: %s ta (legacy, xabar yuborilmadi)", len(media))
    for row_id in new_rows:
        telegram.notify_new_video(row_id)
    return new_rows


def recent_media(n: int) -> List[Any]:
    """Akkauntdagi oxirgi n ta post (joylangan vaqti bo'yicha)."""
    if enabled():
        sync_media()
    return db.query("SELECT id, permalink, caption, service_name, status FROM media_services "
                    "ORDER BY media_ts DESC, id DESC LIMIT ?", (n,))


def find_media_by_link(url: str) -> Optional[int]:
    code = shortcode_of(url)
    if not code:
        return None
    row = db.query("SELECT id FROM media_services WHERE shortcode=?", (code,))
    if not row and enabled():
        sync_media()
        row = db.query("SELECT id FROM media_services WHERE shortcode=?", (code,))
    return row[0]["id"] if row else None


# ---------------- xizmat flow'lari ----------------
def welcome_text(service_id: Optional[int] = None) -> str:
    """Xizmatning o'z matni -> umumiy (standart) matn -> dastlabki matn."""
    if service_id:
        row = db.query("SELECT welcome_text FROM service_flows WHERE crm_service_id=?", (service_id,))
        if row and row[0]["welcome_text"]:
            return row[0]["welcome_text"]
    row = db.query("SELECT value FROM kv WHERE key='welcome_default'")
    return row[0]["value"] if row and row[0]["value"] else DEFAULT_WELCOME


# Umumiy flow (xizmat biriktirilmagan barcha postlar va Direct) — eski "obunachilar oqimi"dagi so'zlar
GENERAL_WORDS = ["+", "+++", "++", "++++", "++++++++", "++++++", "+++++", "+++++++++++", "+++++++++",
                 "++++++++++", "salom", "Assalomu alaykum", "assalom", "alaykum", "narx", "xizmat", "qancha",
                 "nimaga", "Assalomu aleykum", "sale", "salem", "selam", "selom", "gaz", "goz", "gaz balom", "balon",
                 "bolan", "alo", "alyo", "ma'lumot", "malumot", "газ", "газь", "гааааааз", "гааз", "gaaz", "gaaaz",
                 "gaaaaaaz", "gaaaaz", "gaaaaaaaaz", "gaaaaaz"]
STATUS_VAR = "crm_status"  # webhook javobidagi $.status shu o'zgaruvchiga yoziladi
PHONE_VAR_NAME = "crm_phone"  # {{ crm_phone }} — mijoz shu flow'da yozgan raqam


def custom_service_name(key: int) -> Optional[str]:
    if key >= 0:
        return None
    row = db.query("SELECT name FROM custom_services WHERE id=?", (-key,))
    return row[0]["name"] if row else None


def _flow_steps(service_key: int, service_name: str = "") -> List[Dict[str, Any]]:
    """Flow: salom + telefon so'rovi (tugmasiz) -> mijoz javobi (istalgan formatda) -> CRM webhook ->
    servis raqamni tushunmasa qayta so'raydi -> rahmat.
    Raqamni ChatPlace tekshirmaydi (Text turi) — formatni servis o'zi to'g'rilaydi.

    service_key > 0 — CRM xizmat ID; < 0 — admin qo'lda yozgan xizmat; 0 — umumiy flow (xizmatsiz).
    Ism so'ralmaydi: Instagram profilidagi {{ fullName }} ishlatiladi.
    """
    body = {"name": "{{ fullName }}", "phone": "{{ " + PHONE_VAR_NAME + " }}", "instagram": "{{ username }}"}
    if service_key > 0:
        body["service_id"] = str(service_key)
    elif service_key < 0:
        body["service"] = service_name or custom_service_name(service_key) or ""
    body.update({"description": "Instagram orqali murojaat", "source": "instagram", "type": "online"})
    headers = {"Content-Type": "application/json"}
    if settings.webhook_secret:
        headers["X-Webhook-Secret"] = settings.webhook_secret
    x = lambda i: 100 + 460 * i  # noqa: E731
    return [
        {"stepId": 1, "type": "message", "coordinateX": x(0), "coordinateY": 100,
         "content": first_message(welcome_text(service_key or None)), "imageContent": None,
         "callToAction": [], "nextStepId": 3},
        {"stepId": 3, "type": "action", "coordinateX": x(1), "coordinateY": 100,
         "action": {"type": "user_response",
                    "value": {"typeId": 3, "isSave": True, "saveToVariable": PHONE_VAR_NAME},
                    "nextStepId": 4}, "nextStepId": 4},
        {"stepId": 4, "type": "action", "coordinateX": x(3), "coordinateY": 100,
         "action": {"type": "http_request",
                    "value": {"httpRequestMethod": "post", "httpRequestUrl": settings.public_webhook_url,
                              "httpRequestHeaders": headers,
                              "httpRequestJson": json.dumps(body, ensure_ascii=False, indent=2),
                              "httpRequestBodyFormat": "json",
                              "httpRequestMapping": [{"path": "$.status", "variableId": STATUS_VAR}]},
                    "nextStepId": 5}, "nextStepId": 5},
        {"stepId": 5, "type": "condition", "coordinateX": x(4), "coordinateY": 100,
         "condition": {"type": "check_variable",
                       "value": {"variableId": STATUS_VAR, "variableCheckType": "equals",
                                 "variableCheckValue": "invalid_phone"},
                       "nextStepId": 6, "failedStepId": 7},
         "nextStepId": None},
        {"stepId": 6, "type": "message", "coordinateX": x(5), "coordinateY": 350,
         "content": "Raqamni tushuna olmadik 🙏 Iltimos, telefon raqamingizni yozing (masalan: 90 123 45 67)",
         "imageContent": None, "callToAction": [], "nextStepId": 3},
        {"stepId": 7, "type": "message", "coordinateX": x(5), "coordinateY": 100,
         "content": "Bizning xizmatimizni tanlaganingiz uchun rahmat, operatorlarimiz siz bilan tez orada "
                    "bog`lanishadi!\n\n📞 1832 - Qisqa raqami\n\nBizning ijtimoiy tarmoqlarimiz:\n"
                    "https://linktr.ee/21asr_markazi",
         "imageContent": None, "callToAction": [], "nextStepId": None},
    ]


def _triggers(media_uuids: List[str]) -> Dict[str, Any]:
    assert media_uuids, "bo'sh mediaIds = barcha postlar; yuborish taqiqlangan"
    return {"triggerTypes": ["commentEquals"], "startMessages": TRIGGER_WORDS, "mediaIds": media_uuids,
            "startFrequency": 1, "frequencyType": "hour"}


def _create_flow(service_key: int, name: str, triggers: Optional[Dict[str, Any]]) -> Dict[str, Optional[str]]:
    """triggers=None — flow triggersiz va pauzada yaratiladi."""
    args: Dict[str, Any] = {"botId": settings.chatplace_bot_id, "name": name[:255],
                            "steps": _flow_steps(service_key, name.replace("CRM: ", "", 1))}
    if triggers:
        args.update(triggers=triggers, status="active")
    created = client.call("automations_create_from_schema", **args)
    automation_id = created.get("id") if isinstance(created, dict) else None
    if not automation_id:
        raise ChatPlaceError("flow yaratildi, lekin ID qaytmadi")
    step_map = created.get("stepIdMap") or {}
    return {"automation_id": automation_id, "start_message_id": step_map.get("1") or step_map.get(1)}


GENERAL_TRIGGERS = {"triggerTypes": ["messageEquals", "commentEquals"], "startMessages": GENERAL_WORDS,
                    "startFrequency": 1, "frequencyType": "hour"}


def ensure_general_flow() -> str:
    """Xizmat biriktirilmagan postlar va Direct uchun yangi umumiy flow (faqat telefon).

    ChatPlace bir xil kalit so'zni ikki "barcha postlar" flow'ida ruxsat bermaydi, shuning uchun:
    yangi flow triggersiz yaratiladi -> eski flow pauza -> yangisiga trigger beriladi.
    Trigger berilmasa eski flow qayta yoqiladi (rollback). Eski flow hech qachon o'chirilmaydi.
    """
    row = db.query("SELECT value FROM kv WHERE key='general_flow_id'")
    if row:
        return row[0]["value"]
    old = [a for a in _items(client.call("automations_list", botId=settings.chatplace_bot_id))
           if a.get("name") == "obunachilar oqimi"]
    flow = _create_flow(0, "CRM: umumiy (xizmatsiz)", None)
    new_id = flow["automation_id"]
    if old:
        db.execute("INSERT OR REPLACE INTO kv(key, value) VALUES ('old_main_flow_id', ?)", (old[0]["id"],))
        client.call("automations_change_status", automationId=old[0]["id"], status="paused")
    try:
        client.call("automations_triggers_set", automationId=new_id, **GENERAL_TRIGGERS)
        client.call("automations_change_status", automationId=new_id, status="active")
    except ChatPlaceError:
        if old:
            client.call("automations_change_status", automationId=old[0]["id"], status="active")
        client.call("automations_delete", automationId=new_id)
        log.error("Umumiy flow'ga trigger berilmadi — eski flow qayta yoqildi")
        raise
    db.execute("INSERT OR REPLACE INTO kv(key, value) VALUES ('general_flow_id', ?)", (new_id,))
    db.execute("INSERT OR REPLACE INTO kv(key, value) VALUES ('general_start_message_id', ?)",
               (flow["start_message_id"] or "",))
    log.info("Umumiy flow yoqildi, eski 'obunachilar oqimi' pauzada")
    return new_id


def rebuild_general_flow() -> None:
    """Umumiy flow'ni yangi tuzilma bilan qayta yaratadi (xavfsiz almashtirish, xatoda rollback)."""
    row = db.query("SELECT value FROM kv WHERE key='general_flow_id'")
    if not row:
        return
    old_id = row[0]["value"]
    flow = _create_flow(0, "CRM: umumiy (xizmatsiz)", None)
    client.call("automations_change_status", automationId=old_id, status="paused")
    try:
        client.call("automations_triggers_set", automationId=flow["automation_id"], **GENERAL_TRIGGERS)
        client.call("automations_change_status", automationId=flow["automation_id"], status="active")
    except ChatPlaceError:
        client.call("automations_change_status", automationId=old_id, status="active")
        client.call("automations_delete", automationId=flow["automation_id"])
        raise
    db.execute("INSERT OR REPLACE INTO kv(key, value) VALUES ('general_flow_id', ?)", (flow["automation_id"],))
    db.execute("INSERT OR REPLACE INTO kv(key, value) VALUES ('general_start_message_id', ?)",
               (flow["start_message_id"] or "",))
    client.call("automations_delete", automationId=old_id)
    log.info("Umumiy flow qayta yaratildi")


def restore_old_general_flow() -> None:
    """Qaytarish: yangi umumiy flow pauza, eski 'obunachilar oqimi' yana faol."""
    new = db.query("SELECT value FROM kv WHERE key='general_flow_id'")
    old = db.query("SELECT value FROM kv WHERE key='old_main_flow_id'")
    if new:
        client.call("automations_change_status", automationId=new[0]["value"], status="paused")
    if old:
        client.call("automations_change_status", automationId=old[0]["value"], status="active")
    db.execute("DELETE FROM kv WHERE key='general_flow_id'")


def rebuild_service_flow(service_key: int) -> None:
    """Xizmat flow'ini yangi tuzilma bilan qayta yaratadi.

    ChatPlace bir post + kalit so'zni ikki flow'da ruxsat bermaydi: yangi flow triggersiz yaratiladi ->
    eski pauza -> yangisiga trigger -> eski o'chiriladi. Xatoda eski flow qayta yoqiladi.
    """
    row = db.query("SELECT automation_id, service_name FROM service_flows WHERE crm_service_id=?", (service_key,))
    if not row:
        return
    old_id, name = row[0]["automation_id"], row[0]["service_name"] or ""
    uuids = [r["cp_media_uuid"] for r in db.query(
        "SELECT cp_media_uuid FROM media_services WHERE crm_service_id=? AND status='active' "
        "AND cp_media_uuid IS NOT NULL ORDER BY id", (service_key,))]
    if not uuids:
        return
    flow = _create_flow(service_key, f"CRM: {name}", None)
    t = _triggers(uuids)
    client.call("automations_change_status", automationId=old_id, status="paused")
    try:
        client.call("automations_triggers_set", automationId=flow["automation_id"], **t)
        client.call("automations_change_status", automationId=flow["automation_id"], status="active")
    except ChatPlaceError:
        client.call("automations_change_status", automationId=old_id, status="active")
        client.call("automations_delete", automationId=flow["automation_id"])
        raise
    db.execute("UPDATE service_flows SET automation_id=?, start_message_id=? WHERE crm_service_id=?",
               (flow["automation_id"], flow["start_message_id"], service_key))
    client.call("automations_delete", automationId=old_id)
    log.info("Flow qayta yaratildi: xizmat=%s", service_key)


def sync_service_flow(service_id: int, service_name: str) -> None:
    """Xizmat flow'ini shu xizmatga biriktirilgan videolar ro'yxati bilan moslaydi."""
    uuids = [r["cp_media_uuid"] for r in db.query(
        "SELECT cp_media_uuid FROM media_services WHERE crm_service_id=? AND status='active' "
        "AND cp_media_uuid IS NOT NULL ORDER BY id", (service_id,))]
    flow = db.query("SELECT automation_id FROM service_flows WHERE crm_service_id=?", (service_id,))

    if not uuids:
        # Video qolmadi -> flow o'chiriladi (bo'sh mediaIds "barcha postlar" degani; pauzadagi eski flow
        # keyinroq eski tuzilma bilan qayta yoqilib qolmasligi uchun ham). Kerak bo'lsa yangidan yaratiladi.
        if flow:
            client.call("automations_delete", automationId=flow[0]["automation_id"])
            db.execute("DELETE FROM service_flows WHERE crm_service_id=?", (service_id,))
        return

    if not flow:
        created = _create_flow(service_id, f"CRM: {service_name}", _triggers(uuids))
        db.execute("INSERT INTO service_flows(crm_service_id, automation_id, service_name, start_message_id) "
                   "VALUES (?,?,?,?) ON CONFLICT(crm_service_id) DO UPDATE SET automation_id=excluded.automation_id, "
                   "service_name=excluded.service_name, start_message_id=excluded.start_message_id",
                   (service_id, created["automation_id"], service_name, created["start_message_id"]))
        log.info("ChatPlace flow yaratildi: xizmat=%s videolar=%s", service_id, len(uuids))
        return

    automation_id = flow[0]["automation_id"]
    t = _triggers(uuids)
    client.call("automations_triggers_set", automationId=automation_id, triggerTypes=t["triggerTypes"],
                startMessages=t["startMessages"], mediaIds=t["mediaIds"], startFrequency=t["startFrequency"],
                frequencyType=t["frequencyType"])
    client.call("automations_change_status", automationId=automation_id, status="active")
    log.info("ChatPlace flow yangilandi: xizmat=%s videolar=%s", service_id, len(uuids))


def _start_message_id(service_id: int) -> Optional[str]:
    row = db.query("SELECT automation_id, start_message_id FROM service_flows WHERE crm_service_id=?", (service_id,))
    if not row:
        return None
    if row[0]["start_message_id"]:
        return row[0]["start_message_id"]
    detail = client.call("automations_get_detail", automationId=row[0]["automation_id"])
    for step in (detail or {}).get("steps", []):
        for msg in step.get("messages", []):
            if msg.get("isFirstMessage"):
                db.execute("UPDATE service_flows SET start_message_id=? WHERE crm_service_id=?", (msg["id"], service_id))
                return msg["id"]
    return None


def set_welcome(service_id: Optional[int], text: str) -> Dict[str, Any]:
    """Birinchi xabar matnini o'zgartiradi.

    service_id berilsa — faqat shu xizmat flow'i. None — umumiy matn: keyingi yangi flow'lar va
    o'z matni yo'q barcha mavjud flow'lar. Natija: {"updated": n, "errors": [...]}.
    """
    text = (text or "").strip()
    if not text:
        raise ValueError("Matn bo'sh")
    if len(text) > WELCOME_MAX:
        raise ValueError(f"Matn juda uzun ({len(text)} belgi, maksimal {WELCOME_MAX})")

    if service_id:
        db.execute("UPDATE service_flows SET welcome_text=? WHERE crm_service_id=?", (text, service_id))
        targets = [service_id]
    else:
        db.execute("INSERT OR REPLACE INTO kv(key, value) VALUES ('welcome_default', ?)", (text,))
        targets = [r["crm_service_id"] for r in db.query(
            "SELECT crm_service_id FROM service_flows WHERE welcome_text IS NULL OR welcome_text=''")]

    updated, errors = 0, []
    if not service_id:  # umumiy matn umumiy flow'ga ham qo'llanadi
        gen = db.query("SELECT value FROM kv WHERE key='general_start_message_id'")
        if gen and gen[0]["value"]:
            try:
                client.call("automations_messages_update", messageId=gen[0]["value"], text=first_message(text))
                updated += 1
            except ChatPlaceError as e:
                errors.append(f"umumiy: {e}")
    for sid in targets:
        try:
            msg_id = _start_message_id(sid)
            if not msg_id:
                errors.append(f"{sid}: birinchi xabar topilmadi")
                continue
            client.call("automations_messages_update", messageId=msg_id, text=first_message(text))
            updated += 1
        except ChatPlaceError as e:
            errors.append(f"{sid}: {e}")
    return {"updated": updated, "errors": errors}


class MediaSyncWorker(threading.Thread):
    def __init__(self):
        super().__init__(name="chatplace-media-sync", daemon=True)
        self.stop_event = threading.Event()

    def run(self):
        while True:
            try:
                sync_media()
            except Exception as e:
                log.warning("Postlarni sinxronlash xatosi: %s", e)
            if self.stop_event.wait(settings.media_sync_interval):
                return
