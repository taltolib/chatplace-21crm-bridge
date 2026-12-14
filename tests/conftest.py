"""Test muhiti: haqiqiy CRM va Telegram'ga HECH QANDAY so'rov ketmaydi (responses mock)."""
import os
import sys

import pytest
import responses

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CRM = "https://crm.test"
TG = "https://api.telegram.org"

SERVICES = [
    {"id": 101, "name": "Kredit tarixini olishga cheklov o‘rnatish"},
    {"id": 202, "name": "Taksi litsenziya"},
    {"id": 303, "name": "Konsultatsiya"},
    {"id": 404, "name": "+ plus xizmat"},
]


@pytest.fixture()
def env(tmp_path, monkeypatch):
    from bridge import config, db
    from bridge.crm import crm

    s = config.settings
    monkeypatch.setattr(s, "crm_base_url", CRM)
    monkeypatch.setattr(s, "crm_username", "u")
    monkeypatch.setattr(s, "crm_password", "p")
    monkeypatch.setattr(s, "crm_ip_add", "1.2.3.4")
    monkeypatch.setattr(s, "db_path", str(tmp_path / "test.db"))
    monkeypatch.setattr(s, "webhook_secret", "")
    monkeypatch.setattr(s, "run_workers", False)
    monkeypatch.setattr(s, "telegram_token", "TESTTOKEN")
    monkeypatch.setattr(s, "telegram_admin_ids", frozenset({555}))
    monkeypatch.setattr(s, "retry_base", 0)
    monkeypatch.setattr(s, "chatplace_api_key", "CPKEY")
    monkeypatch.setattr(s, "chatplace_bot_id", "BOT1")
    from bridge.chatplace import client as cp_client
    cp_client._sid = None
    db.close()
    crm._token = None
    crm._services = None
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        rsps.add(responses.POST, f"{CRM}/accounts/token/", json={"access": "A", "refresh": "R"})
        rsps.add(responses.GET, f"{CRM}/app/services", json=SERVICES)
        rsps.add(responses.POST, f"{TG}/botTESTTOKEN/sendMessage", json={"ok": True, "result": {}})
        rsps.add(responses.POST, f"{TG}/botTESTTOKEN/answerCallbackQuery", json={"ok": True, "result": True})
        yield rsps
    db.close()


@pytest.fixture()
def client(env):
    from fastapi.testclient import TestClient
    from bridge.web import app
    with TestClient(app) as c:
        yield c


class FakeChatPlace:
    """ChatPlace MCP serverining mock'i. Har bir tools/call yozib boriladi."""

    def __init__(self, rsps):
        import json
        self.calls = []          # [(tool, arguments)]
        self.media = []          # automations_triggers_list_instagram_media javobi
        self.fail = set()        # shu tool'lar xato qaytaradi
        self._n = 0

        def handler(request):
            body = json.loads(request.body)
            method = body.get("method")
            if method == "initialize":
                return 200, {"mcp-session-id": "S1", "content-type": "application/json"}, json.dumps(
                    {"jsonrpc": "2.0", "id": 1, "result": {}})
            if method == "notifications/initialized":
                return 202, {}, ""
            tool, args = body["params"]["name"], body["params"]["arguments"]
            self.calls.append((tool, args))
            if tool in self.fail:
                res = {"isError": True, "content": [{"type": "text", "text": "Validation failed"}]}
            else:
                res = {"structuredContent": self._result(tool, args), "content": []}
            return 200, {"content-type": "application/json"}, json.dumps({"jsonrpc": "2.0", "id": 2, "result": res})

        rsps.add_callback(responses.POST, "https://mcp.chatplace.io/mcp", callback=handler)

    def _result(self, tool, args):
        if tool == "automations_triggers_list_instagram_media":
            return self.media
        if tool == "automations_create_from_schema":
            self._n += 1
            return {"id": f"AUTO-{self._n}", "name": args["name"], "status": "Active",
                    "stepIdMap": {"1": f"MSG-{self._n}", "2": "x"}}
        return {"ok": True}

    def tool_calls(self, name):
        return [a for t, a in self.calls if t == name]


@pytest.fixture()
def cp(env):
    return FakeChatPlace(env)


def media_item(n, caption=""):
    return {"id": f"uuid-{n}", "mediaId": int(f"1800000000000000{n}"), "caption": caption,
            "permalink": f"https://www.instagram.com/reel/CODE{n}/", "timestamp": 1794000000 + n}


def crm_ok(rsps, client_id=11, lead_id=77, existing=None):
    """Mijoz qidiruvi, mijoz yaratish va lead yaratish uchun muvaffaqiyatli javoblar."""
    rsps.add(responses.GET, f"{CRM}/app/clients", json=existing or [])
    rsps.add(responses.POST, f"{CRM}/app/clients/create-client/", json={"id": client_id}, status=201)
    rsps.add(responses.POST, f"{CRM}/app/leads/create-lead/", json={"id": lead_id}, status=201)


def calls(rsps, method, path):
    import json
    return [json.loads(c.request.body) if c.request.body else None
            for c in rsps.calls if c.request.method == method and c.request.url.split("?")[0].endswith(path)]
