"""Real-Gmail reader for the experimental inbox scanner, tested with a FAKE Gmail (no network, no account)."""
import base64

import pytest

from app import app
from src.round3 import gmail_reader, inbox_scan


def b64(s):
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


FAKE = {
    "m1": {"id": "m1", "payload": {"headers": [{"name": "From", "value": "PocketPay Security <sec@p0cketpay-login.example>"},
                                               {"name": "Subject", "value": "Wallet locked"}],
                                   "mimeType": "multipart/alternative",
                                   "parts": [{"mimeType": "text/plain", "body": {"data": b64(
                                       "Your wallet is LOCKED. Verify now at http://p0cketpay-login.example/verify and reply with your OTP.")}}]}},
    "m2": {"id": "m2", "payload": {"headers": [{"name": "From", "value": "Ms Rahman <rahman@campus.example>"},
                                               {"name": "Subject", "value": "Science fair"}],
                                   "mimeType": "text/html", "body": {"data": b64("<p>Bring your posters on <b>Thursday</b>.</p>")}}},
}


class FakeResp:
    def __init__(self, data, ok=True):
        self._d, self.ok = data, ok

    def json(self):
        return self._d

    def raise_for_status(self):
        pass


class FakeSession:
    def __init__(self):
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append(url)
        if url.endswith("/messages"):
            return FakeResp({"messages": [{"id": "m1"}, {"id": "m2"}]})
        return FakeResp(FAKE[url.rsplit("/", 1)[-1]])


@pytest.fixture
def client():
    return app.test_client()


@pytest.fixture
def fake_gmail(monkeypatch):
    s = FakeSession()
    monkeypatch.setattr(gmail_reader, "_session", lambda: s)
    return s


def test_reads_text_and_html_bodies(fake_gmail):
    msgs, err = gmail_reader.fetch(10)
    assert err is None and [m["id"] for m in msgs] == ["m1", "m2"]
    assert "OTP" in msgs[0]["text"] and msgs[1]["text"] == "Bring your posters on Thursday ."
    assert msgs[0]["link"].endswith("/m1")


def test_only_read_only_permission_is_requested():
    assert gmail_reader.SCOPES == ["https://www.googleapis.com/auth/gmail.readonly"]


def test_gmail_scan_refused_without_consent_and_nothing_is_fetched(client, fake_gmail):
    inbox_scan.set_consent(False)
    r = client.post("/api/inbox/scan", json={"source": "gmail"})
    assert r.status_code == 403 and fake_gmail.calls == []          # not a single email was read


def test_gmail_scan_flags_the_phishing_email(client, fake_gmail):
    inbox_scan.set_consent(True)
    try:
        out = client.post("/api/inbox/scan", json={"source": "gmail", "max": 10}).get_json()
        levels = {m["subject"]: m["level"] for m in out["results"]}
        assert levels["Wallet locked"] == "high" and levels["Science fair"] == "none"
        assert out["stored"] is False
    finally:
        inbox_scan.set_consent(False)


def test_connect_needs_consent_and_this_computer(client):
    inbox_scan.set_consent(False)
    assert client.post("/api/inbox/gmail/connect").status_code == 403
    inbox_scan.set_consent(True)
    try:
        r = client.post("/api/inbox/gmail/connect", environ_base={"REMOTE_ADDR": "203.0.113.9"})
        assert r.status_code == 403 and "own laptop" in r.get_json()["error"]
    finally:
        inbox_scan.set_consent(False)


def test_switching_consent_off_disconnects(client, monkeypatch):
    monkeypatch.setattr(gmail_reader, "_creds", object())
    monkeypatch.setattr(gmail_reader, "disconnect", lambda: setattr(gmail_reader, "_creds", None) or {})
    client.post("/api/inbox/consent", json={"granted": False})      # switching OFF needs no sign-in
    assert gmail_reader._creds is None
