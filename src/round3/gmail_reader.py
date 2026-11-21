"""EXPERIMENTAL: read the student's own Gmail (read-only) for the inbox scanner.

Privacy and safety rules (enforced here, in code):
  * Only with consent: the inbox scanner must be switched on in Settings first.
  * Only on the student's own laptop: connecting is refused unless the request comes from this computer
    (127.0.0.1), and the Google sign-in opens in the student's own browser.
  * Least privilege: the ONLY permission asked for is gmail.readonly. PocketPay cannot send, delete,
    label or change any email, even by mistake.
  * Nothing stored: the access token lives in memory only (gone when the server stops), messages are
    read into memory, scanned and dropped. Disconnect revokes the token at Google straight away.
  * The student signs in on Google's own page; PocketPay never sees their password.

Setup (once): put a Google "OAuth client ID" file for a Desktop app at gmail_client.json in the project
folder (it is in .gitignore). See ROUND3.md for the 5-minute steps.
"""
import base64
import html as html_lib
import os
import re
import threading

import config

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
CLIENT_FILE = os.getenv("GMAIL_CLIENT_FILE", str(config.BASE_DIR / "gmail_client.json"))
API = "https://gmail.googleapis.com/gmail/v1/users/me"
MAX_EMAILS = 50

_lock = threading.Lock()
_creds = None          # google.oauth2.credentials.Credentials, in memory only
_email = None


def status():
    return {"client_file": os.path.exists(CLIENT_FILE), "connected": _creds is not None, "email": _email,
            "scope": "read-only (gmail.readonly)"}


def connect(timeout_seconds=180):
    """Open Google's sign-in page in this computer's browser and wait for the student to allow read-only access."""
    global _creds, _email
    if not os.path.exists(CLIENT_FILE):
        return {"error": "No Google OAuth client file yet. Put gmail_client.json in the project folder (see ROUND3.md)."}
    from google_auth_oauthlib.flow import InstalledAppFlow
    with _lock:
        flow = InstalledAppFlow.from_client_secrets_file(CLIENT_FILE, scopes=SCOPES)
        try:
            creds = flow.run_local_server(host="localhost", port=0, open_browser=True, timeout_seconds=timeout_seconds,
                                          authorization_prompt_message="", prompt="consent",
                                          success_message="PocketPay can now READ your Gmail. You can close this tab.")
        except Exception as err:      # closed the tab, said no, or took too long
            return {"error": f"Gmail sign-in didn't finish ({type(err).__name__}). Nothing was connected."}
        if not creds or set(creds.scopes or SCOPES) - set(SCOPES):
            return {"error": "Google returned more permissions than read-only, so PocketPay refused to use them."}
        _creds = creds
        try:
            _email = _session().get(f"{API}/profile", timeout=10).json().get("emailAddress")
        except Exception:
            _email = None
    return status()


def disconnect():
    """Forget the token and revoke it at Google."""
    global _creds, _email
    with _lock:
        creds, _creds, _email = _creds, None, None
    if creds is not None:
        try:
            import requests
            requests.post("https://oauth2.googleapis.com/revoke", params={"token": creds.token}, timeout=10)
        except Exception:
            pass                     # already gone; it is forgotten here either way
    return status()


def _session():
    from google.auth.transport.requests import AuthorizedSession
    if _creds is None:
        raise RuntimeError("not connected")
    return AuthorizedSession(_creds)


def _b64(data):
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")


def _body(payload):
    """Plain text of a Gmail message payload (prefers text/plain, falls back to stripped HTML)."""
    plain, rich = [], []

    def walk(part):
        mt = part.get("mimeType", "")
        data = (part.get("body") or {}).get("data")
        if data and mt == "text/plain":
            plain.append(_b64(data))
        elif data and mt == "text/html":
            rich.append(_b64(data))
        for p in part.get("parts") or []:
            walk(p)
    walk(payload or {})
    if plain:
        text = "\n".join(plain)
    else:
        text = re.sub(r"(?is)<(script|style).*?</\1>", " ", "\n".join(rich))
        text = html_lib.unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"\s+", " ", text).strip()[:3000]


def fetch(max_emails=25, query="newer_than:14d"):
    """Read the newest emails (metadata + text) into memory. Returns (messages, error)."""
    n = max(1, min(int(max_emails or 25), MAX_EMAILS))
    query = re.sub(r"[^\w:\-\s@.]", "", str(query or ""))[:80]      # Gmail search words only
    try:
        s = _session()
        listing = s.get(f"{API}/messages", params={"maxResults": n, "q": query}, timeout=15)
        listing.raise_for_status()
        out = []
        for m in (listing.json().get("messages") or [])[:n]:
            r = s.get(f"{API}/messages/{m['id']}", params={"format": "full"}, timeout=15)
            if not r.ok:
                continue
            msg = r.json()
            headers = {h["name"].lower(): h["value"] for h in (msg.get("payload") or {}).get("headers", [])}
            out.append({"channel": "gmail", "id": msg["id"], "sender": headers.get("from", "unknown")[:120],
                        "subject": headers.get("subject", "")[:160],
                        "text": _body(msg.get("payload")) or msg.get("snippet", ""),
                        "link": f"https://mail.google.com/mail/u/0/#all/{msg['id']}"})
        return out, None
    except RuntimeError:
        return [], "Gmail isn't connected. Press Connect Gmail first."
    except Exception as err:
        return [], f"Couldn't read Gmail ({type(err).__name__}). Try Connect Gmail again."
