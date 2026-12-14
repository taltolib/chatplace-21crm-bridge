"""Topshiriqdagi test holatlari (10-band). CRM, Telegram va ChatPlace — hammasi mock."""
import json

import responses

from conftest import CRM, TG, calls, crm_ok, media_item


def lead_body(**kw):
    body = {"name": "Ali", "phone": "998901234567", "instagram": "ali_uz", "service_id": "101",
            "description": "Instagram orqali murojaat", "source": "instagram", "type": "online"}
    body.update(kw)
    return body


def tg_messages(env):
    return calls(env, "POST", "/sendMessage")


def callback(media_row_id, service_id, admin=555):
    from bridge import telegram
    telegram.handle_update({"callback_query": {"id": "q", "from": {"id": admin},
                                               "data": f"svc:{media_row_id}:{service_id}"}})


def seed_and_add_new(cp, *new):
    """Birinchi sinxron: eski postlar (legacy). Keyin yangi postlar paydo bo'ladi."""
    from bridge import chatplace
    cp.media = [media_item(1, "eski post")]
    chatplace.sync_media()
    cp.media += list(new)
    return chatplace.sync_media()


# ---------- 1, 2: video -> xizmat (flow yuborgan service_id orqali) ----------
def test_video1_and_video2_get_different_services(client, env):
    crm_ok(env)
    r1 = client.post("/webhook/chatplace", json=lead_body(service_id="101"))
    r2 = client.post("/webhook/chatplace", json=lead_body(phone="998931112233", service_id="202"))
    assert r1.json()["service_id"] == 101 and r2.json()["service_id"] == 202
    sent = calls(env, "POST", "/app/leads/create-lead/")
    assert [p["service"] for p in sent] == [101, 202]
    assert sent[1]["title"] == "Taksi litsenziya"


def test_unknown_service_id_not_trusted(client, env):
    crm_ok(env)
    r = client.post("/webhook/chatplace", json=lead_body(service_id="999999"))
    assert r.json()["service_id"] is None


# ---------- yangi video aniqlanishi va ChatPlace flow'ini avtomatik sozlash ----------
def test_first_sync_is_silent_then_new_video_notifies(client, env, cp):
    new = seed_and_add_new(cp, media_item(2, "✅ Taksi litsenziya olmoqchimisiz?"))
    from bridge import db
    assert db.query("SELECT status FROM media_services WHERE video_key=?", ("18000000000000001",))[0][0] == "legacy"
    assert len(new) == 1
    msgs = tg_messages(env)
    assert len(msgs) == 1 and "CODE2" in msgs[0]["text"]          # faqat yangi video uchun xabar
    buttons = msgs[0]["reply_markup"]["inline_keyboard"]           # matndan tavsiya: "Taksi litsenziya"
    assert any(b[0]["callback_data"] == f"svc:{new[0]}:202" for b in buttons)


def test_assign_creates_service_flow_bound_to_video(client, env, cp):
    new = seed_and_add_new(cp, media_item(2))
    callback(new[0], 202)
    created = cp.tool_calls("automations_create_from_schema")
    assert len(created) == 1
    c = created[0]
    assert c["name"] == "CRM: Taksi litsenziya" and c["status"] == "active"
    assert c["triggers"]["mediaIds"] == ["uuid-2"] and c["triggers"]["triggerTypes"] == ["commentEquals"]
    assert "+" in c["triggers"]["startMessages"]
    http = [s for s in c["steps"] if s["type"] == "action" and s["action"]["type"] == "http_request"][0]
    body = json.loads(http["action"]["value"]["httpRequestJson"])
    assert body["service_id"] == "202" and body["instagram"] == "{{ username }}"   # username endi to'ldiriladi
    assert body["name"] == "{{ fullName }}"                                         # ism so'ralmaydi
    # tizimdagi {{ phone }} (eski kartochka raqami) emas — shu flow'da yozilgan raqam
    assert body["phone"] == "{{ crm_phone }}"
    inputs = [s for s in c["steps"] if s["type"] == "action" and s["action"]["type"] == "user_response"]
    assert len(inputs) == 1 and inputs[0]["action"]["value"]["typeId"] == 3          # faqat telefon, istalgan format
    assert inputs[0]["action"]["value"]["saveToVariable"] == "crm_phone"
    first = c["steps"][0]
    assert first["callToAction"] == [] and first["nextStepId"] == inputs[0]["stepId"]   # "Boshlash" tugmasi yo'q
    assert "Telefon raqamingizni yozing" in first["content"]
    # servis rad etsa: $.status -> condition -> qayta so'rash bloki -> yana telefon kiritish
    assert http["action"]["value"]["httpRequestMapping"] == [{"path": "$.status", "variableId": "crm_status"}]
    cond = [s for s in c["steps"] if s["type"] == "condition"][0]["condition"]
    assert cond["value"]["variableCheckValue"] == "invalid_phone"
    retry = [s for s in c["steps"] if s["stepId"] == cond["nextStepId"]][0]
    assert retry["nextStepId"] == inputs[0]["stepId"]
    ids = {s["stepId"] for s in c["steps"]}
    for st in c["steps"]:
        for ref in [st.get("nextStepId"), (st.get("action") or {}).get("nextStepId"),
                    (st.get("condition") or {}).get("nextStepId"), (st.get("condition") or {}).get("failedStepId")] + \
                   [b.get("nextStepId") for b in st.get("callToAction") or []]:
            assert ref is None or (ref in ids and ref != 1)
    assert "✅" in tg_messages(env)[-1]["text"]


def test_second_video_same_service_updates_flow(client, env, cp):
    new = seed_and_add_new(cp, media_item(2), media_item(3))
    callback(new[0], 202)
    callback(new[1], 202)
    assert len(cp.tool_calls("automations_create_from_schema")) == 1
    upd = cp.tool_calls("automations_triggers_set")[-1]
    assert upd["automationId"] == "AUTO-1" and upd["mediaIds"] == ["uuid-2", "uuid-3"]


def test_reassign_moves_video_and_never_sends_empty_media_list(client, env, cp):
    new = seed_and_add_new(cp, media_item(2))
    callback(new[0], 202)            # Taksi flow: [uuid-2]
    callback(new[0], 303)            # endi Konsultatsiya; Taksi flow'da video qolmadi
    for args in cp.tool_calls("automations_triggers_set"):
        assert args["mediaIds"], "bo'sh mediaIds = BARCHA postlar — taqiqlangan"
    for args in cp.tool_calls("automations_create_from_schema"):
        assert args["triggers"]["mediaIds"]
    assert {"automationId": "AUTO-1"} in cp.tool_calls("automations_delete")      # bo'sh flow o'chiriladi


def test_reassign_removes_from_old_flow_first(client, env, cp):
    new = seed_and_add_new(cp, media_item(2), media_item(3))
    callback(new[0], 202)          # AUTO-1: [uuid-2]
    callback(new[1], 202)          # AUTO-1: [uuid-2, uuid-3]
    cp.calls.clear()
    callback(new[0], 303)          # uuid-2 -> Konsultatsiya
    seq = [(t, a.get("automationId"), tuple(a.get("mediaIds") or (a.get("triggers") or {}).get("mediaIds") or ()))
           for t, a in cp.calls if t in ("automations_triggers_set", "automations_create_from_schema")]
    assert seq[0] == ("automations_triggers_set", "AUTO-1", ("uuid-3",))   # avval eskisidan olinadi
    assert seq[1][0] == "automations_create_from_schema" and seq[1][2] == ("uuid-2",)


def test_reassign_failure_restores_old(client, env, cp):
    from bridge import db
    new = seed_and_add_new(cp, media_item(2))
    callback(new[0], 202)
    cp.fail.add("automations_create_from_schema")      # yangi xizmat flow'i yaratilmaydi
    callback(new[0], 303)
    row = db.query("SELECT crm_service_id, status FROM media_services WHERE id=?", (new[0],))[0]
    assert row[:] == (202, "active")
    # eski xizmat flow'i qayta tiklandi (yangi tuzilma bilan) va video unga qaytdi
    last = [a for t, a in cp.calls if t == "automations_create_from_schema"][-1]
    assert last["name"] == "CRM: Taksi litsenziya" and last["triggers"]["mediaIds"] == ["uuid-2"]
    assert "❌" in tg_messages(env)[-1]["text"]


def test_chatplace_error_reverts_and_tells_admin(client, env, cp):
    from bridge import db
    new = seed_and_add_new(cp, media_item(2))
    cp.fail.add("automations_create_from_schema")
    callback(new[0], 202)
    assert db.query("SELECT status FROM media_services WHERE id=?", (new[0],))[0][0] == "pending"
    assert "❌" in tg_messages(env)[-1]["text"]
    assert ("chatplace",) in [tuple(r) for r in db.query("SELECT source FROM event_log")]


def test_admin_link_to_old_post(client, env, cp):
    from bridge import telegram
    seed_and_add_new(cp)
    telegram.handle_update({"message": {"chat": {"id": 555}, "text": "https://www.instagram.com/reel/CODE1/?igsh=x"}})
    assert "CODE1" in tg_messages(env)[-1]["text"]
    telegram.handle_update({"message": {"chat": {"id": 555}, "text": "konsult"}})
    data = tg_messages(env)[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    assert data.endswith(":303")


def test_non_admin_cannot_assign(client, env, cp):
    from bridge import db
    new = seed_and_add_new(cp, media_item(2))
    callback(new[0], 202, admin=999)
    assert db.query("SELECT status FROM media_services WHERE id=?", (new[0],))[0][0] == "pending"
    assert cp.tool_calls("automations_create_from_schema") == []


# ---------- 3: username ----------
def test_username_saved(client, env):
    crm_ok(env)
    client.post("/webhook/chatplace", json=lead_body(instagram="@ali_uz"))
    assert calls(env, "POST", "/app/clients/create-client/")[0]["instagram"] == "ali_uz"
    assert "Instagram: ali_uz" in calls(env, "POST", "/app/leads/create-lead/")[0]["description"]


def test_unfilled_placeholder_ignored(client, env):
    crm_ok(env)
    client.post("/webhook/chatplace", json=lead_body(instagram="{{ instagram }}"))
    assert calls(env, "POST", "/app/clients/create-client/")[0]["instagram"] == ""


# ---------- 4, 5: telefon ----------
def test_phone_normalization_any_format():
    from bridge.phone import normalize_phone
    ok = ["901234567", "998901234567", "+998901234567", "+998 (90) 123-45-67", "90 123 45 67", "90-123-45-67",
          "(90) 1234567", "0901234567", "8 90 123 45 67", "00998901234567", "+998 998 90 123 45 67",
          "+998 0 90 123 45 67", "+27901234567", "raqamim 901234567", "Tel: +998-90-123-45-67, rahmat",
          "９０１２３４５６７", "90.123.45.67", " 90 123 45 67 \n", "90 123 45 67 va 93 111 22 33"]
    for v in ok:
        assert normalize_phone(v) == "+998901234567", v
    bad = ["", "12345", "+99890123456", "abc", "+998000000000", "+998777777777",
           "salom", "9012345", "+1234567", "+7 777 777 77 77", "1234567890123"]
    for v in bad:
        assert normalize_phone(v) is None, v


def test_foreign_phone_accepted():
    from bridge.phone import normalize_phone
    cases = {"+7 991 123 45 85": "+79911234585", "+79911234585": "+79911234585", "89911234585": "+79911234585",
             "79911234585": "+79911234585", "0079911234585": "+79911234585", "+1 (555) 123-4567": "+15551234567",
             "+90 532 123 45 67": "+905321234567", "raqamim +82 10 1234 5678": "+821012345678",
             "+992 93 123 4567": "+992931234567"}
    for raw, want in cases.items():
        assert normalize_phone(raw) == want, raw


def test_foreign_phone_lead_sent_with_exact_client_match(client, env):
    # Oxiri bir xil boshqa davlat raqami mavjud mijozga ulanib qolmasligi kerak
    crm_ok(env, existing=[{"id": 5, "name": "Boshqa", "phone": "+998911234585"}])
    r = client.post("/webhook/chatplace", json=lead_body(phone="+7 991 123 45 85"))
    assert r.json()["status"] == "sent"
    assert calls(env, "POST", "/app/clients/create-client/")[0]["phone"] == "+79911234585"


def test_invalid_phone_rejected_and_admin_alerted(client, env):
    r = client.post("/webhook/chatplace", json=lead_body(phone="12345"))
    # 200 + status: ChatPlace $.status ni o'qib raqamni qayta so'raydi
    assert r.status_code == 200 and r.json()["status"] == "invalid_phone" and r.json()["ok"] is False
    assert not [c for c in env.calls if c.request.url.startswith(CRM)]
    assert "12345" in tg_messages(env)[-1]["text"] and "ali_uz" in tg_messages(env)[-1]["text"]
    assert client.post("/webhook/chatplace", json=lead_body(phone="")).json()["status"] == "invalid_phone"
    assert client.post("/webhook/chatplace", json=lead_body(phone="998777777777")).json()["status"] == "invalid_phone"


# ---------- 7: CRM'ga to'g'ri ma'lumot ----------
def test_crm_payload(client, env):
    crm_ok(env, client_id=11, lead_id=77)
    r = client.post("/webhook/chatplace", json=lead_body(phone="90 123 45 67", service_id="303"))
    assert r.json() == {"ok": True, "status": "sent", "duplicate": False, "lead_id": 77, "client_id": 11,
                        "service_id": 303}
    assert calls(env, "POST", "/app/clients/create-client/")[0] == {
        "name": "Ali", "phone": "+998901234567", "instagram": "ali_uz"}
    lead = calls(env, "POST", "/app/leads/create-lead/")[0]
    assert lead["client"] == 11 and lead["service"] == 303 and lead["title"] == "Konsultatsiya"
    assert lead["source"] == "instagram" and lead["type"] == "online"
    search = [c.request for c in env.calls if "/app/clients?" in c.request.url][0]
    assert "search=901234567" in search.url


def test_existing_client_reused(client, env):
    crm_ok(env, existing=[{"id": 5, "name": "Ali", "phone": "+998901234567"}])
    r = client.post("/webhook/chatplace", json=lead_body())
    assert r.json()["client_id"] == 5
    assert calls(env, "POST", "/app/clients/create-client/") == []


# ---------- 8: dublikat ----------
def test_duplicate_webhook(client, env):
    crm_ok(env)
    r1 = client.post("/webhook/chatplace", json=lead_body())
    r2 = client.post("/webhook/chatplace", json=lead_body())
    r3 = client.post("/webhook/chatplace", json=lead_body(service_id="202"))   # boshqa xizmat — yangi lead
    assert r2.json()["duplicate"] is True and r2.json()["lead_id"] == r1.json()["lead_id"]
    assert r3.json()["duplicate"] is False
    assert len(calls(env, "POST", "/app/leads/create-lead/")) == 2


# ---------- 10, 11: CRM ishlamasa / tiklansa ----------
def test_crm_down_then_recovers(client, env):
    from bridge import db, leads
    env.add(responses.GET, f"{CRM}/app/clients", json=[])
    env.add(responses.POST, f"{CRM}/app/clients/create-client/", json={"id": 11}, status=201)
    env.add(responses.POST, f"{CRM}/app/leads/create-lead/", body="Server Error: secret-internal-info", status=503)
    r = client.post("/webhook/chatplace", json=lead_body())
    assert r.status_code == 200 and r.json()["status"] == "queued"
    assert "secret-internal-info" not in r.text
    row = db.query("SELECT status, attempts, crm_client_id FROM leads")[0]
    assert row["status"] == "pending" and row["attempts"] == 1 and row["crm_client_id"] == 11
    assert db.query("SELECT source, http_status FROM event_log")[0][:] == ("crm", 503)

    env.replace(responses.POST, f"{CRM}/app/leads/create-lead/", json={"id": 88}, status=201)
    db.execute("UPDATE leads SET next_attempt_at=0")
    assert leads.retry_due() == 1
    row = db.query("SELECT status, crm_lead_id FROM leads")[0]
    assert row["status"] == "sent" and row["crm_lead_id"] == 88
    assert len(calls(env, "POST", "/app/clients/create-client/")) == 1   # mijoz qayta yaratilmadi


def test_crm_network_down_lead_kept(client, env):
    import requests
    from bridge import db
    env.replace(responses.POST, f"{CRM}/accounts/token/", body=requests.ConnectionError("down"))
    r = client.post("/webhook/chatplace", json=lead_body(service_id=""))
    assert r.status_code == 200 and r.json()["status"] == "queued"
    assert db.query("SELECT status FROM leads")[0][0] == "pending"


def test_token_refreshed_on_401(client, env):
    env.add(responses.GET, f"{CRM}/app/clients", status=401)
    env.add(responses.GET, f"{CRM}/app/clients", json=[])
    env.add(responses.POST, f"{CRM}/app/clients/create-client/", json={"id": 11}, status=201)
    env.add(responses.POST, f"{CRM}/app/leads/create-lead/", json={"id": 77}, status=201)
    r = client.post("/webhook/chatplace", json=lead_body())
    assert r.json()["status"] == "sent"
    assert len(calls(env, "POST", "/accounts/token/")) == 2


# ---------- 12: tashqi API xatolari jurnali ----------
def test_external_api_errors_logged(client, env):
    from bridge import db
    env.replace(responses.POST, f"{TG}/botTESTTOKEN/sendMessage",
                json={"ok": False, "error_code": 403, "description": "bot was blocked"})
    client.post("/webhook/chatplace", json=lead_body(phone="1"))  # adminga xabar urinishi
    assert ("telegram", 403) in [tuple(r) for r in db.query("SELECT source, http_status FROM event_log")]


# ---------- eski umumiy flow (xizmat nomi bilan) buzilmagan ----------
def test_old_chatplace_format_still_works(client, env):
    crm_ok(env)
    r = client.post("/webhook/chatplace", json={"name": "Sur'at", "phone": "+27904504596", "instagram": "",
                                                "service": "Konsultatsiya",
                                                "description": "Instagram orqali murojaat",
                                                "source": "instagram", "type": "online"})
    assert r.status_code == 200 and r.json()["service_id"] == 303
    assert calls(env, "POST", "/app/clients/create-client/")[0]["phone"] == "+998904504596"


def test_legacy_service_name_exact_only(client, env):
    crm_ok(env)
    assert client.post("/webhook/chatplace", json=lead_body(service_id="", service="taksi LITSENZIYA")
                       ).json()["service_id"] == 202
    assert client.post("/webhook/chatplace", json=lead_body(service_id="", phone="998931112233", service="+")
                       ).json()["service_id"] is None


# ---------- xavfsizlik va validatsiya ----------
def test_webhook_secret(client, env, monkeypatch):
    from bridge.config import settings
    monkeypatch.setattr(settings, "webhook_secret", "s3cret")
    assert client.post("/webhook/chatplace", json=lead_body()).status_code == 401
    crm_ok(env)
    assert client.post("/webhook/chatplace", json=lead_body(), headers={"X-Webhook-Secret": "s3cret"}).status_code == 200


def test_flow_includes_secret_header_when_set(client, env, cp, monkeypatch):
    from bridge.config import settings
    monkeypatch.setattr(settings, "webhook_secret", "s3cret")
    new = seed_and_add_new(cp, media_item(2))
    callback(new[0], 202)
    c = cp.tool_calls("automations_create_from_schema")[0]
    http = [s for s in c["steps"] if s["type"] == "action" and s["action"]["type"] == "http_request"][0]
    assert http["action"]["value"]["httpRequestHeaders"]["X-Webhook-Secret"] == "s3cret"


def test_validation(client, env):
    assert client.post("/webhook/chatplace", content=b"not json",
                       headers={"content-type": "application/json"}).json()["error"] == "invalid_body"
    assert client.post("/webhook/chatplace", json=lead_body(name="x" * 500)).json()["error"] == "invalid_input"
    assert client.post("/webhook/chatplace", json=lead_body(due_date="ertaga")).json()["error"] == "invalid_input"


def test_multipart_form(client, env):
    crm_ok(env)
    r = client.post("/webhook/chatplace", data={"name": "Ali", "phone": "901234567", "service": "Konsultatsiya"})
    assert r.status_code == 200 and r.json()["service_id"] == 303


def test_mask_phone():
    from bridge.phone import mask_phone
    assert mask_phone("+998901234567") == "+9989******67"


# ---------- /oxirgi N: oxirgi postlarga xizmat biriktirish ----------
def tg(text, chat=555):
    from bridge import telegram
    telegram.handle_update({"message": {"chat": {"id": chat}, "text": text}})


def tg_cb(data, admin=555):
    from bridge import telegram
    telegram.handle_update({"callback_query": {"id": "q", "from": {"id": admin}, "data": data}})


def test_recent_posts_listed_newest_first_and_assignable(client, env, cp):
    cp.media = [media_item(i, f"post {i}") for i in range(1, 8)]
    tg("/oxirgi 3")
    msgs = tg_messages(env)
    cards = [m for m in msgs if m.get("reply_markup")]
    assert len(cards) == 3
    assert "CODE7" in cards[0]["text"] and "CODE5" in cards[2]["text"]      # eng yangisi birinchi
    pick = cards[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    tg_cb(pick)                                                              # "Xizmat tanlash"
    tg("taksi")
    svc_btn = tg_messages(env)[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    tg_cb(svc_btn)
    created = cp.tool_calls("automations_create_from_schema")
    assert created and created[0]["triggers"]["mediaIds"] == ["uuid-7"]


def test_recent_limit_bounds(client, env, cp):
    cp.media = [media_item(i) for i in range(1, 30)]
    tg("/oxirgi 100")
    assert len([m for m in tg_messages(env) if m.get("reply_markup")]) == 20
    tg("/oxirgi abc")
    assert len([m for m in tg_messages(env) if m.get("reply_markup")]) == 25    # 20 + standart 5


# ---------- /matn: birinchi xabarni o'zgartirish ----------
def test_default_welcome_used_for_new_flows(client, env, cp):
    tg("/matn")
    tg_cb("wtxt:0")
    tg("Salom {{ firstName }}! Yangi matn")
    assert "✅" in tg_messages(env)[-1]["text"]
    new = seed_and_add_new(cp, media_item(2))
    callback(new[0], 202)
    first = cp.tool_calls("automations_create_from_schema")[0]["steps"][0]
    assert first["content"].startswith("Salom {{ firstName }}! Yangi matn\n\n📞 Telefon raqamingizni yozing")
    assert first["callToAction"] == []


def test_service_welcome_updates_existing_flow(client, env, cp):
    new = seed_and_add_new(cp, media_item(2))
    callback(new[0], 202)                     # flow AUTO-1, birinchi xabar MSG-1
    tg_cb("wtxt:202")
    tg("Taksi litsenziya bo'yicha salom!")
    upd = cp.tool_calls("automations_messages_update")
    assert len(upd) == 1 and upd[0]["messageId"] == "MSG-1"
    assert upd[0]["text"].startswith("Taksi litsenziya bo'yicha salom!\n\n📞")   # telefon so'rovi doim qo'shiladi
    # keyin umumiy matn o'zgarsa — o'z matni bor flow tegilmaydi
    tg_cb("wtxt:0")
    tg("Umumiy yangi")
    assert len(cp.tool_calls("automations_messages_update")) == 1


def test_default_welcome_updates_flows_without_override(client, env, cp):
    new = seed_and_add_new(cp, media_item(2), media_item(3))
    callback(new[0], 202)
    callback(new[1], 303)
    tg_cb("wtxt:0")
    tg("Hammaga yangi salom")
    assert {a["messageId"] for a in cp.tool_calls("automations_messages_update")} == {"MSG-1", "MSG-2"}
    assert "yangilangan flow'lar: 2" in tg_messages(env)[-1]["text"]


def test_welcome_too_long_rejected_and_cancel(client, env, cp):
    tg_cb("wtxt:0")
    tg("x" * 1001)
    assert "❌" in tg_messages(env)[-1]["text"]
    tg("/bekor")
    tg("oddiy matn")       # endi matn sifatida qabul qilinmaydi
    from bridge import chatplace
    assert chatplace.welcome_text() == chatplace.DEFAULT_WELCOME


def test_non_admin_cannot_change_welcome(client, env, cp):
    tg_cb("wtxt:0", admin=999)
    tg("buzilgan matn", chat=999)
    from bridge import chatplace
    assert chatplace.welcome_text() == chatplace.DEFAULT_WELCOME


# ---------- xizmatsiz lead (umumiy flow) adminga xabar ----------
def test_serviceless_lead_notifies_admin(client, env):
    crm_ok(env)
    r = client.post("/webhook/chatplace", json=lead_body(service_id=""))
    assert r.json()["status"] == "sent" and r.json()["service_id"] is None
    assert "Xizmatsiz lead" in tg_messages(env)[-1]["text"]
    assert "Xizmat aniqlanmagan" in calls(env, "POST", "/app/leads/create-lead/")[0]["description"]


# ---------- CRM'da yo'q xizmat nomini qo'lda yozish ----------
def test_manual_service_name(client, env, cp):
    crm_ok(env)
    new = seed_and_add_new(cp, media_item(2))
    tg_cb(f"pick:{new[0]}")
    tg("Avto sug'urta maxsus")
    btns = tg_messages(env)[-1]["reply_markup"]["inline_keyboard"]
    assert btns[-1][0]["callback_data"] == f"man:{new[0]}"
    tg_cb(btns[-1][0]["callback_data"])
    c = cp.tool_calls("automations_create_from_schema")[0]
    assert c["name"] == "CRM: Avto sug'urta maxsus"
    http = [s for s in c["steps"] if s["type"] == "action" and s["action"]["type"] == "http_request"][0]
    body = json.loads(http["action"]["value"]["httpRequestJson"])
    assert body["service"] == "Avto sug'urta maxsus" and "service_id" not in body
    # flow yuborgan so'rov: lead nom bilan, xizmat ID'siz
    r = client.post("/webhook/chatplace", json={"name": "Ali", "phone": "998901234567", "instagram": "ali",
                                                "service": "Avto sug'urta maxsus"})
    assert r.json()["service_id"] is None
    lead = calls(env, "POST", "/app/leads/create-lead/")[0]
    assert lead["title"] == "Avto sug'urta maxsus" and "Xizmat: Avto sug'urta maxsus" in lead["description"]
    assert "Xizmatsiz lead" not in tg_messages(env)[-1]["text"]   # nom bor — ogohlantirish shart emas


# ---------- umumiy flow: faqat telefon, eski flow pauzaga ----------
def test_general_flow_created_and_old_paused(client, env, cp):
    from bridge import chatplace, db
    cp.calls.clear()
    orig = cp._result
    cp._result = lambda t, a: [{"id": "OLD", "name": "obunachilar oqimi"}] if t == "automations_list" else orig(t, a)
    gid = chatplace.ensure_general_flow()
    c = cp.tool_calls("automations_create_from_schema")[0]
    assert "triggers" not in c                                          # avval triggersiz yaratiladi
    order = [t for t, _ in cp.calls if t in ("automations_change_status", "automations_triggers_set")]
    assert order == ["automations_change_status", "automations_triggers_set", "automations_change_status"]
    trig = cp.tool_calls("automations_triggers_set")[0]
    assert "mediaIds" not in trig and set(trig["triggerTypes"]) == {"messageEquals", "commentEquals"}
    body = json.loads([s for s in c["steps"] if s["type"] == "action"
                       and s["action"]["type"] == "http_request"][0]["action"]["value"]["httpRequestJson"])
    assert "service_id" not in body and "service" not in body
    assert {"automationId": "OLD", "status": "paused"} in cp.tool_calls("automations_change_status")
    assert cp.tool_calls("automations_delete") == []                  # eski flow o'chirilmaydi
    assert db.query("SELECT value FROM kv WHERE key='old_main_flow_id'")[0][0] == "OLD"
    assert chatplace.ensure_general_flow() == gid                        # ikkinchi marta yaratmaydi
    assert len(cp.tool_calls("automations_create_from_schema")) == 1


def test_rebuild_service_flow(client, env, cp):
    from bridge import chatplace, db
    new = seed_and_add_new(cp, media_item(2))
    callback(new[0], 202)
    chatplace.rebuild_service_flow(202)
    assert len(cp.tool_calls("automations_create_from_schema")) == 2
    assert "triggers" not in cp.tool_calls("automations_create_from_schema")[1]
    assert cp.tool_calls("automations_triggers_set")[-1]["mediaIds"] == ["uuid-2"]
    assert cp.tool_calls("automations_delete") == [{"automationId": "AUTO-1"}]
    assert db.query("SELECT automation_id, start_message_id FROM service_flows WHERE crm_service_id=202")[0][:] == \
        ("AUTO-2", "MSG-2")


def test_general_flow_rollback_when_triggers_fail(client, env, cp):
    from bridge import chatplace, db
    import pytest
    orig = cp._result
    cp._result = lambda t, a: [{"id": "OLD", "name": "obunachilar oqimi"}] if t == "automations_list" else orig(t, a)
    cp.fail.add("automations_triggers_set")
    with pytest.raises(chatplace.ChatPlaceError):
        chatplace.ensure_general_flow()
    st = cp.tool_calls("automations_change_status")
    assert st[0] == {"automationId": "OLD", "status": "paused"} and st[-1] == {"automationId": "OLD", "status": "active"}
    assert cp.tool_calls("automations_delete") == [{"automationId": "AUTO-1"}]   # faqat yangi (bo'sh) flow
    assert not db.query("SELECT 1 FROM kv WHERE key='general_flow_id'")


def test_crm_gets_normalized_phone_from_messy_input(client, env):
    crm_ok(env)
    r = client.post("/webhook/chatplace", json=lead_body(phone="raqamim 8 (90) 123-45-67"))
    assert r.json()["status"] == "sent"
    assert calls(env, "POST", "/app/clients/create-client/")[0]["phone"] == "+998901234567"
    assert "Telefon: +998901234567" in calls(env, "POST", "/app/leads/create-lead/")[0]["description"]


def test_rebuild_general_flow(client, env, cp):
    from bridge import chatplace, db
    orig = cp._result
    cp._result = lambda t, a: [{"id": "OLD", "name": "obunachilar oqimi"}] if t == "automations_list" else orig(t, a)
    first_id = chatplace.ensure_general_flow()
    chatplace.rebuild_general_flow()
    new_id = db.query("SELECT value FROM kv WHERE key='general_flow_id'")[0][0]
    assert new_id != first_id
    assert cp.tool_calls("automations_delete") == [{"automationId": first_id}]
    assert db.query("SELECT value FROM kv WHERE key='old_main_flow_id'")[0][0] == "OLD"   # eski saqlanadi


def test_phone_prompt_not_duplicated():
    from bridge.chatplace import first_message, PHONE_PROMPT
    assert first_message("Salom!") == "Salom!\n\n" + PHONE_PROMPT
    assert first_message("Hurmatli {{ firstName }} Telefon raqamingizni yuboring") == \
        "Hurmatli {{ firstName }} Telefon raqamingizni yuboring"
