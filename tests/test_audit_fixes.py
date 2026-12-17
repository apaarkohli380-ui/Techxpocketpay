"""Fixes from the project audit: sign-in on write endpoints, and the Groq skip in the AI fallback chain."""
import time

import pytest

import config
from app import app
from src import db, llm_client
from src.round3 import access

PIN = config.ROLE_PINS


@pytest.fixture(autouse=True)
def fresh_limits():
    access.reset()
    yield
    access.reset()


@pytest.fixture
def client():
    return app.test_client()


def sign_in(client, role, handle=None):
    return client.post("/api/session", json={"role": role, "handle": handle, "pin": PIN[role]})


def balance(handle):
    c = db.connect()
    b = db.row(c, "SELECT balance_aed FROM students WHERE handle=?", handle)["balance_aed"]
    c.close()
    return b


STAFF_WRITES = [
    ("/api/recipients", {"handle": "@totally_legit_shop", "kind": "vendor", "verified": True, "trust_score": 100}),
    ("/api/students", {"handle": "@rich_kid", "age": 17, "balance_aed": 100000}),
    ("/api/reset", {}), ("/api/demos/remove", {}), ("/api/run_all", {}), ("/api/burst", {"size": 3}),
    ("/api/settings/outage", {"on": True}), ("/api/ai_mode", {"mode": "chain"}),
]


@pytest.mark.parametrize("path,body", STAFF_WRITES)
def test_staff_only_writes_are_refused_when_not_signed_in(client, path, body):
    assert client.post(path, json=body).status_code == 403
    sign_in(client, "student", "@aisha_s")
    assert client.post(path, json=body).status_code == 403


def test_staff_can_still_add_a_recipient(client):
    sign_in(client, "staff")
    r = client.post("/api/recipients", json={"handle": "@audit_test_shop", "display_name": "Audit shop", "kind": "vendor",
                                             "trust_score": 80, "account_age_days": 400})
    assert r.status_code == 200, r.get_json()


def test_nobody_can_pay_from_a_wallet_without_signing_in(client):
    before = balance("@zara_k")
    r = client.post("/api/custom", json={"sender": "@zara_k", "recipient": "@campus_canteen", "amount_aed": 10})
    assert r.status_code == 403 and "Sign in as @zara_k" in r.get_json()["error"]
    assert balance("@zara_k") == before


def test_a_student_cannot_pay_from_another_students_wallet(client):
    sign_in(client, "student", "@aisha_s")
    r = client.post("/api/custom", json={"sender": "@zara_k", "recipient": "@campus_canteen", "amount_aed": 10})
    assert r.status_code == 403 and "Only @zara_k" in r.get_json()["error"]
    ok = client.post("/api/custom", json={"sender": "@aisha_s", "recipient": "@campus_canteen", "amount_aed": 5})
    assert ok.status_code == 200 and ok.get_json()["case"]


def test_audit_log_and_case_export_are_not_public(client):
    assert client.get("/api/audit.csv").status_code == 403
    assert client.get("/api/audit").status_code == 403
    sign_in(client, "student", "@aisha_s")
    case = client.post("/api/custom", json={"sender": "@aisha_s", "recipient": "@campus_canteen", "amount_aed": 5}).get_json()["case"]
    assert client.get(f"/api/export/{case['case_id']}").status_code == 200          # her own case
    sign_in(client, "student", "@zara_k")
    assert client.get(f"/api/export/{case['case_id']}").status_code == 403          # not someone else's
    sign_in(client, "staff")
    assert client.get("/api/audit.csv").status_code == 200


def test_inbox_consent_needs_a_signed_in_student_to_switch_on(client):
    assert client.post("/api/inbox/consent", json={"granted": True}).status_code == 403
    sign_in(client, "student", "@aisha_s")
    try:
        out = client.post("/api/inbox/consent", json={"granted": True}).get_json()
        assert out["granted"] and "@aisha_s" in out["by"]
    finally:
        client.post("/api/inbox/consent", json={"granted": False})


def test_calls_list_is_empty_when_not_signed_in(client):
    assert client.get("/api/calls").get_json() == []


# ---------- the AI fallback chain no longer skips Groq ----------
def _fake_providers(monkeypatch, timeouts):
    provs = [{"id": f"p{i}", "name": f"P{i}", "configured": True, "timeout": t, "key": "x", "url": "x", "model": "m"}
             for i, t in enumerate(timeouts)]
    monkeypatch.setattr(llm_client, "available_providers", lambda: provs)
    monkeypatch.setattr(config, "FORCE_OFFLINE", False)
    monkeypatch.setattr(config, "AI_CHAIN_BUDGET_SECONDS", 30.0)
    llm_client._COOLDOWN.clear()
    return provs


def test_a_provider_whose_timeout_equals_the_budget_is_asked(monkeypatch):
    _fake_providers(monkeypatch, [30])
    asked = []
    monkeypatch.setattr(llm_client, "_ask", lambda p, m, timeout=None: asked.append((p["id"], timeout)) or ("ok", None))
    text, name = llm_client.chat([{"role": "user", "content": "hi"}])
    assert text == "ok" and name == "P0"
    assert asked and asked[0][1] <= 30


def test_a_fast_failure_still_leaves_time_for_the_next_provider(monkeypatch):
    _fake_providers(monkeypatch, [30, 30])
    asked = []
    def fake(p, m, timeout=None):
        asked.append(p["id"])
        return (None, "AuthenticationError") if p["id"] == "p0" else ("ok", None)
    monkeypatch.setattr(llm_client, "_ask", fake)
    assert llm_client.chat([{"role": "user", "content": "hi"}])[1] == "P1"
    assert asked == ["p0", "p1"]


def test_a_provider_slower_than_the_whole_budget_is_skipped(monkeypatch):
    _fake_providers(monkeypatch, [60, 30])
    asked = []
    monkeypatch.setattr(llm_client, "_ask", lambda p, m, timeout=None: asked.append(p["id"]) or ("ok", None))
    logs = []
    assert llm_client.chat([{"role": "user", "content": "hi"}], log=logs.append)[1] == "P1"
    assert asked == ["p1"] and "more than the whole" in logs[0]


def test_the_call_timeout_is_cut_to_the_time_left(monkeypatch):
    _fake_providers(monkeypatch, [30, 30])
    timeouts = []
    def fake(p, m, timeout=None):
        timeouts.append(timeout)
        if p["id"] == "p0":
            time.sleep(0.3)
            return None, "APITimeoutError"
        return "ok", None
    monkeypatch.setattr(llm_client, "_ask", fake)
    llm_client.chat([{"role": "user", "content": "hi"}])
    assert timeouts[1] < timeouts[0] <= 30


def test_saving_a_call_needs_that_student_signed_in(client):
    body = {"number": "+971500000001", "transcript": "hi, are you coming to practice?", "final": True,
            "student": "@aisha_s", "duration_s": 20}
    r = client.post("/api/call/analyze", json=body)
    assert r.status_code == 403 and "Sign in as @aisha_s" in r.get_json()["error"]
    sign_in(client, "student", "@aisha_s")
    assert client.post("/api/call/analyze", json=body).status_code == 200
    live = client.post("/api/call/analyze", json={**body, "final": False})            # live checks stay open
    assert live.status_code == 200


def test_inbox_flags_login_phishing_that_asks_for_no_money():
    from src.round3 import inbox_scan
    inbox_scan.set_consent(True)
    try:
        msgs = inbox_scan.parse_text("From: PocketPay Support <help@pocketpay-secure.example>\nSubject: Account locked\n\n"
                                     "Your wallet is locked. Verify now at http://pocketpay-secure.example/login "
                                     "or lose your balance today.", "mail.eml")
        r = inbox_scan.scan(msgs)["results"][0]
        assert r["level"] in ("medium", "high") and "threatens your account" in r["signs"]
        plain = inbox_scan.scan([{"sender": "Ms Rahman", "text": "The science fair is on Thursday."}])["results"][0]
        assert plain["level"] == "none"
    finally:
        inbox_scan.set_consent(False)
