"""HTTP qismi: /health va /webhook/chatplace (manzil o'zgarmagan)."""
import hmac
import html
import json
import logging
from contextlib import asynccontextmanager
from typing import Any, Dict, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError, field_validator

from . import chatplace, db, leads, telegram
from .config import settings
from .phone import mask_phone, normalize_phone

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("chatplace-21crm")


class IncomingLead(BaseModel):
    """ChatPlace'dan keladigan ma'lumot. Ortiqcha uzun qiymatlar rad etiladi."""
    name: str = Field("", max_length=200)
    phone: str = Field("", max_length=40)
    instagram: str = Field("", max_length=100)
    service: str = Field("", max_length=300)
    service_id: str = Field("", max_length=20)
    description: str = Field("", max_length=3000)
    source: str = Field("instagram", max_length=50)
    type: str = Field("online", max_length=50)
    due_date: str = Field("", max_length=20)
    event_id: str = Field("", max_length=200)

    @field_validator("*", mode="before")
    @classmethod
    def _to_str(cls, v):
        if v is None:
            return ""
        if isinstance(v, (int, float)):
            return str(v)
        if not isinstance(v, str):
            raise ValueError("matn bo'lishi kerak")
        v = v.strip()
        # ChatPlace o'zgaruvchi bo'sh bo'lsa "{{username}}" ko'rinishida yuborishi mumkin
        return "" if v.startswith("{{") and v.endswith("}}") else v

    @field_validator("instagram")
    @classmethod
    def _username(cls, v):
        return v.lstrip("@")

    @field_validator("due_date")
    @classmethod
    def _due(cls, v):
        from datetime import date
        if v:
            date.fromisoformat(v)  # YYYY-MM-DD bo'lmasa ValueError
        return v


def _first(data: Dict[str, Any], *keys) -> Any:
    for k in keys:
        if data.get(k) not in (None, ""):
            return data[k]
    return None


def _flatten(body: Dict[str, Any]) -> Dict[str, Any]:
    data = dict(body)
    for key in ("data", "variables", "contact", "answers"):
        if isinstance(body.get(key), dict):
            data = {**data, **body[key]}
    return {
        "name": _first(data, "name", "client_name", "full_name"),
        "phone": _first(data, "phone", "phone_number", "mobile", "tel", "telephone"),
        "instagram": _first(data, "instagram", "instagram_username", "username"),
        "service": _first(data, "service", "service_name"),
        "service_id": _first(data, "service_id"),
        "description": _first(data, "description", "message", "comment"),
        "source": _first(data, "source") or "instagram",
        "type": _first(data, "type") or "online",
        "due_date": _first(data, "due_date"),
        "event_id": _first(data, "event_id"),
    }


def _error(status: int, code: str, message: str) -> JSONResponse:
    # Ichki tafsilotlar (CRM javobi, stack trace) hech qachon tashqariga chiqmaydi
    return JSONResponse(status_code=status, content={"ok": False, "status": code, "error": code, "message": message})


def _invalid_phone() -> JSONResponse:
    # 200: ChatPlace javobdagi $.status ni o'zgaruvchiga yozadi va flow raqamni qayta so'raydi
    return _error(200, "invalid_phone", "Telefon raqami noto'g'ri. Masalan: 998901234567")


_workers = []


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.connect()
    if settings.run_workers:
        w = leads.RetryWorker()
        w.start()
        _workers.append(w)
        if telegram.enabled():
            t = telegram.TelegramPoller()
            t.start()
            _workers.append(t)
        else:
            log.warning("TELEGRAM_BOT_TOKEN yo'q — admin bot o'chiq")
        if chatplace.enabled():
            m = chatplace.MediaSyncWorker()
            m.start()
            _workers.append(m)
        else:
            log.warning("CHATPLACE_API_KEY yo'q — yangi videolar kuzatilmaydi")
    yield
    for w in _workers:
        w.stop_event.set()
    _workers.clear()


app = FastAPI(title="ChatPlace -> 21CRM Bridge", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/health")
def health():
    return {"ok": True, "service": "chatplace-21crm-bridge"}


@app.post("/webhook/chatplace")
async def chatplace_webhook(request: Request):
    if settings.webhook_secret:
        supplied = request.headers.get("X-Webhook-Secret", "")
        if not hmac.compare_digest(supplied.encode(), settings.webhook_secret.encode()):
            return _error(401, "unauthorized", "Invalid webhook secret")

    content_type = request.headers.get("content-type", "")
    try:
        if content_type.startswith(("multipart/form-data", "application/x-www-form-urlencoded")):
            body = dict(await request.form())
        else:
            raw = await request.body()
            if len(raw) > 64_000:
                return _error(413, "too_large", "Request body too large")
            body = json.loads(raw.decode("utf-8"))
        if not isinstance(body, dict):
            raise ValueError
    except Exception:
        return _error(400, "invalid_body", "Request body must be valid JSON or form-data")

    try:
        incoming = IncomingLead(**_flatten(body))
    except ValidationError as e:
        fields = sorted({str(err["loc"][0]) for err in e.errors() if err.get("loc")})
        return _error(400, "invalid_input", f"Invalid fields: {', '.join(fields)}")

    if not incoming.phone:
        return _invalid_phone()
    phone = normalize_phone(incoming.phone)
    if not phone:
        log.info("Noto'g'ri telefon: %s", mask_phone(incoming.phone))
        # Lead yo'qolmasin: admin qo'lda bog'lanishi uchun xabar
        telegram.notify_admins(f"⚠️ Noto'g'ri telefon keldi: {html.escape(incoming.phone[:40])}\n"
                               f"Instagram: @{html.escape(incoming.instagram or '-')}, "
                               f"ism: {html.escape(incoming.name or '-')}\n(Mijozdan raqam qayta so'raldi)")
        return _invalid_phone()

    log.info("ChatPlace webhook: name=%s phone=%s instagram=%s service=%s service_id=%s",
             incoming.name, mask_phone(phone), incoming.instagram, incoming.service, incoming.service_id)

    # CRM so'rovlari bloklovchi — event loop'ni to'xtatmaslik uchun threadpool'da
    from starlette.concurrency import run_in_threadpool
    try:
        result = await run_in_threadpool(leads.accept, incoming.model_dump(), phone)
    except Exception:
        log.exception("Webhook ichki xatosi")
        return _error(500, "internal_error", "Internal error")
    return result
