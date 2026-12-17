"""Round 3 governance: who may press which button, and rate limits. Through the real HTTP routes."""
import pytest

import config
from app import app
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


def sign_in(client, role, handle=None, pin=None):
    return client.post("/api/session", json={"role": role, "handle": handle, "pin": pin or PIN[role]})


def held_payment(client, sender="@aisha_s", to="@lina_m", amount=45):
    sign_in(client, "student", sender)                          # only the student may pay from their wallet
    r = client.post("/api/custom", json={"sender": sender, "recipient": to, "amount_aed": amount, "message": "my old calculator"})
    client.post("/api/session", json={"role": None})            # then sign out again
    return r.get_json()["case"]


def test_nobody_signed_in_cannot_approve_and_the_attempt_is_logged(client):
    case = held_payment(client)
    r = client.post(f"/api/cases/{case['case_id']}/confirm")
    body = r.get_json()
    assert r.status_code == 403 and "Sign in as student" in body["error"]
    assert body["case"]["state"] == "PENDING_CONFIRMATION"
    assert any(e["title"].startswith("REJECTED: confirm by nobody") for e in body["log"])


def test_student_can_only_confirm_their_own_payment(client):
    case = held_payment(client, sender="@aisha_s")
    sign_in(client, "student", "@zara_k")
    r = client.post(f"/api/cases/{case['case_id']}/confirm")
    assert r.status_code == 403 and "payment is from @aisha_s" in r.get_json()["error"]
    sign_in(client, "student", "@aisha_s")
    ok = client.post(f"/api/cases/{case['case_id']}/confirm").get_json()
    assert ok["case"]["state"] == "CONFIRMED_CANCELLABLE"
    assert any("student @aisha_s" in (e["detail"] or "") for e in ok["log"] if e["title"].startswith("STATE"))


def test_only_this_students_guardian_can_approve(client):
    case = held_payment(client, sender="@zara_k", to="@maya_r", amount=150)
    assert case["state"] == "PENDING_GUARDIAN"
    sign_in(client, "guardian", "@aisha_s")                      # someone else's guardian
    assert client.post(f"/api/cases/{case['case_id']}/guardian_approve").status_code == 403
    sign_in(client, "staff")                                       # staff is not the guardian either
    assert client.post(f"/api/cases/{case['case_id']}/guardian_approve").status_code == 403
    sign_in(client, "guardian", "@zara_k")
    ok = client.post(f"/api/cases/{case['case_id']}/guardian_approve").get_json()
    assert ok["case"]["state"] == "CLEARED"


def test_wrong_pin_is_refused(client):
    r = sign_in(client, "staff", pin="0000")
    assert r.status_code == 403 and client.get("/api/session").get_json()["who"] is None


def test_rules_need_staff_and_changes_record_who(client):
    assert client.post("/api/rules", json={"rules": {"PEER_AUTO_CLEAR_MAX_AED": 60}}).status_code == 403
    sign_in(client, "staff")
    out = client.post("/api/rules", json={"rules": {"PEER_AUTO_CLEAR_MAX_AED": 60}}).get_json()
    assert out["rules"]["PEER_AUTO_CLEAR_MAX_AED"] == 60
    assert out["history"][0]["who"] == "staff: Ms Rahman" and out["history"][0]["rule"] == "PEER_AUTO_CLEAR_MAX_AED"
    client.post("/api/rules", json={"reset": True})


def test_agent_requests_are_rate_limited(client, monkeypatch):
    monkeypatch.setitem(config.RATE_LIMITS, "agent_per_min", 2)
    sign_in(client, "student", "@aisha_s")
    codes = [client.post("/api/custom", json={"sender": "@aisha_s", "recipient": "@campus_canteen", "amount_aed": 5}).status_code
             for _ in range(3)]
    assert codes == [200, 200, 429]
    r = client.post("/api/custom", json={"sender": "@aisha_s", "recipient": "@campus_canteen", "amount_aed": 5})
    assert r.headers.get("Retry-After") and "wait" in r.get_json()["error"]
    assert client.get("/api/rules").status_code == 200          # reading the page still works


def test_pin_guessing_is_slowed_down(client, monkeypatch):
    monkeypatch.setitem(config.RATE_LIMITS, "signin_per_min", 3)
    codes = [sign_in(client, "staff", pin=f"{i:04d}").status_code for i in range(4)]
    assert codes[-1] == 429
