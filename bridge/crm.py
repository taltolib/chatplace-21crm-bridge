"""21CRM API mijozi.

Faqat hujjatlashtirilgan va ishlab turgan endpointlar ishlatiladi:
  POST /accounts/token/, GET /app/clients?search=, POST /app/clients/create-client/,
  GET /app/services, POST /app/leads/create-lead/
"""
import logging
import re
import threading
import time
from typing import Any, Dict, List, Optional

import requests

from .config import settings
from .phone import is_uzbek, national_part

log = logging.getLogger("chatplace-21crm.crm")


class CRMError(Exception):
    """CRM xatosi. str() — tashqariga chiqarish xavfsiz bo'lgan qisqa matn."""

    def __init__(self, operation: str, status: Optional[int] = None, retryable: bool = True):
        self.operation = operation
        self.status = status
        self.retryable = retryable
        super().__init__(f"CRM {operation} xatosi (status={status})")


class CRMClient:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})
        self._lock = threading.Lock()
        self._token: Optional[str] = None
        self._token_at = 0.0
        self._services: Optional[List[Dict[str, Any]]] = None
        self._services_at = 0.0

    # ---------- token (keshlanadi, 401 da yangilanadi) ----------
    def _fetch_token(self) -> str:
        payload = {"username": settings.crm_username, "password": settings.crm_password,
                   "ip_add": settings.crm_ip_add}
        try:
            r = self.session.post(f"{settings.crm_base_url}/accounts/token/", json=payload,
                                  timeout=settings.crm_timeout, allow_redirects=False)
        except requests.RequestException as e:
            log.warning("CRM token: tarmoq xatosi: %s", type(e).__name__)
            raise CRMError("token") from None
        if r.status_code != 200:
            # 307 = IP whitelistda emas, 401 = login/parol xato. Javob matni logga yozilmaydi.
            log.error("CRM token: status=%s", r.status_code)
            raise CRMError("token", r.status_code)
        access = (r.json() or {}).get("access")
        if not access:
            raise CRMError("token", r.status_code)
        return access

    def token(self, force: bool = False) -> str:
        with self._lock:
            if force or not self._token or time.time() - self._token_at > settings.token_ttl:
                self._token = self._fetch_token()
                self._token_at = time.time()
            return self._token

    def _request(self, method: str, path: str, operation: str, ok=(200,), **kw) -> Any:
        for attempt in (1, 2):
            headers = {"Authorization": f"Bearer {self.token(force=attempt == 2)}"}
            try:
                r = self.session.request(method, f"{settings.crm_base_url}{path}", headers=headers,
                                         timeout=settings.crm_timeout, **kw)
            except requests.RequestException as e:
                log.warning("CRM %s: tarmoq xatosi: %s", operation, type(e).__name__)
                raise CRMError(operation) from None
            if r.status_code == 401 and attempt == 1:
                continue  # token eskirgan — bir marta yangilab qayta urinamiz
            if r.status_code in ok:
                return r.json()
            # 4xx (401 dan tashqari) — ma'lumot xatosi, qayta urinish foyda bermaydi (429 bundan mustasno)
            retryable = r.status_code >= 500 or r.status_code in (401, 408, 429)
            log.error("CRM %s: status=%s body=%s", operation, r.status_code, r.text[:300])
            raise CRMError(operation, r.status_code, retryable)
        raise CRMError(operation, 401)

    # ---------- mijozlar ----------
    def find_client_by_phone(self, phone: str) -> Optional[int]:
        target = national_part(phone)
        # O'zbekiston raqami oxirgi 9 raqam bo'yicha (CRM'da 90..., 998..., +998... bo'lishi mumkin);
        # chet el raqami to'liq mos kelishi shart — boshqa davlatdagi shunday oxirli raqam bilan adashmaslik uchun
        full = re.sub(r"\D", "", phone)
        uz = is_uzbek(phone)
        data = self._request("GET", "/app/clients", "client_search", params={"search": target})
        items = data if isinstance(data, list) else (data or {}).get("results", [])
        for item in items:
            for key in ("phone", "phone1", "phone2", "phone3"):
                digits = re.sub(r"\D", "", str(item.get(key) or ""))
                if (digits[-9:] == target if uz else digits == full) and digits and item.get("id"):
                    return int(item["id"])
        return None

    def create_client(self, name: str, phone: str, instagram: str) -> int:
        payload = {"name": name or "Noma'lum", "phone": phone, "instagram": instagram or ""}
        data = self._request("POST", "/app/clients/create-client/", "client_create", ok=(200, 201), json=payload)
        client_id = (data or {}).get("id")
        if not client_id:
            raise CRMError("client_create", None, retryable=False)
        return int(client_id)

    def get_or_create_client(self, name: str, phone: str, instagram: str) -> int:
        existing = self.find_client_by_phone(phone)
        if existing:
            return existing
        return self.create_client(name, phone, instagram)

    # ---------- xizmatlar (keshlanadi) ----------
    def get_services(self, force: bool = False) -> List[Dict[str, Any]]:
        if force or self._services is None or time.time() - self._services_at > settings.services_ttl:
            data = self._request("GET", "/app/services", "services")
            self._services = data if isinstance(data, list) else (data or {}).get("results", [])
            self._services_at = time.time()
        return self._services

    def service_by_id(self, service_id: int) -> Optional[Dict[str, Any]]:
        return next((s for s in self.get_services() if s.get("id") == service_id), None)

    def find_service_by_name(self, name: str) -> Optional[int]:
        """Faqat aniq nom mosligi (katta-kichik harf farqsiz). Substring ishlatilmaydi."""
        target = (name or "").strip().lower()
        if len(target) < 2:
            return None
        for item in self.get_services():
            if str(item.get("name") or "").strip().lower() == target:
                return item.get("id")
        return None

    def search_services(self, query: str, limit: int = 10) -> List[Dict[str, Any]]:
        q = (query or "").strip().lower()
        if len(q) < 2:
            return []
        return [s for s in self.get_services() if q in str(s.get("name") or "").lower()][:limit]

    # ---------- lead ----------
    def create_lead(self, payload: Dict[str, Any]) -> int:
        data = self._request("POST", "/app/leads/create-lead/", "lead_create", ok=(200, 201), json=payload)
        lead_id = (data or {}).get("id")
        if not lead_id:
            raise CRMError("lead_create", None, retryable=False)
        return int(lead_id)


crm = CRMClient()
