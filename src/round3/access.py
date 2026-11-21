"""Who is pressing the button? Role sign-in + rate limiting (Round 3: governance and workload).

Roles (each a signed Flask session cookie, so the browser cannot fake one):
  * student   - signs in as one student; can confirm / cancel ONLY that student's own payments
  * guardian  - signs in as the guardian OF one student; can approve / decline only that student's payments
  * staff     - can release, reject, reverse and escalate any payment, and change the rules
  * (nobody)  - can run checks and look around, but cannot approve or change anything

Each role has a PIN (config.ROLE_PINS, set in .env for a real pilot; demo defaults otherwise). PINs are
compared in constant time, and sign-in attempts are rate limited, so guessing is slow.
Every approval records WHO did it ("staff: Ms Rahman", "guardian of @zara_k"), and every refused attempt is
logged with who tried. The checks live in agent.human_action() and app.py, not in the browser.

Rate limiting: a sliding one-minute window per visitor (IP address) and per bucket:
  * "agent"  - anything that runs the AI agent (payment checks, scans, Buddy): protects the API quota
  * "signin" - PIN attempts: stops guessing
  * "api"    - every other API call: protects the server
A blocked request gets HTTP 429 with "wait N s" and a Retry-After header, never a crash.
"""
import hmac
import threading
import time
from collections import defaultdict, deque

import config

STAFF_NAME = "Ms Rahman"          # synthetic staff member for the demo


def describe(identity):
    """Human-readable 'who' for logs and the UI."""
    if not identity or not identity.get("role"):
        return "nobody (not signed in)"
    role, handle = identity["role"], identity.get("handle")
    if role == "staff":
        return f"staff: {identity.get('name') or STAFF_NAME}"
    if role == "guardian":
        return f"guardian of {handle}" + (f" ({identity['name']})" if identity.get("name") and identity["name"] != handle else "")
    return f"student {handle}"


def check_pin(role, pin):
    expected = str(config.ROLE_PINS.get(role, ""))
    return bool(expected) and hmac.compare_digest(str(pin or "").strip(), expected)


def sign_in(role, pin, handle=None, conn=None, guardian_id=None):
    """Returns (identity, error). Students name their account; guardians pick their persona (linked to one student)."""
    if role not in ("student", "guardian", "staff"):
        return None, "Unknown role."
    if not check_pin(role, pin):
        return None, "Wrong PIN."
    if role == "staff":
        return {"role": "staff", "handle": None, "name": STAFF_NAME}, None
    from src import db
    handle = str(handle or "").strip().lower()
    own = conn is None
    conn = conn or db.connect()
    try:
        if role == "guardian":
            g = (db.row(conn, "SELECT * FROM guardians WHERE id=?", int(guardian_id)) if str(guardian_id or "").isdigit()
                 else db.row(conn, "SELECT * FROM guardians WHERE student_handle=? ORDER BY id LIMIT 1", handle))
            if not g:
                return None, "Pick a guardian (each guardian is linked to one student)."
            return {"role": "guardian", "handle": g["student_handle"], "name": g["name"], "guardian_id": g["id"]}, None
        st = db.row(conn, "SELECT handle FROM students WHERE handle=?", handle)
    finally:
        if own:
            conn.close()
    if not st:
        return None, "Pick a student account."
    return {"role": role, "handle": handle, "name": handle}, None


def may_act(identity, actor, case_sender):
    """(ok, reason): may this signed-in person act as `actor` on a payment sent by `case_sender`?"""
    if not identity or not identity.get("role"):
        return False, f"sign in as {actor} first"
    if identity["role"] != actor:
        return False, f"only a {actor} can do this (signed in as {describe(identity)})"
    if actor in ("student", "guardian") and identity.get("handle") != case_sender:
        who = "this student" if actor == "student" else "this student's guardian"
        return False, f"only {who} can do this: the payment is from {case_sender}, signed in as {describe(identity)}"
    return True, ""


# ---------------- rate limiting ----------------
_hits = defaultdict(deque)
_lock = threading.Lock()
blocked_count = 0


def limits():
    return {"agent": config.RATE_LIMITS["agent_per_min"], "signin": config.RATE_LIMITS["signin_per_min"],
            "api": config.RATE_LIMITS["api_per_min"]}


def hit(client, bucket, cost=1, now=None):
    """Record a request. Returns (allowed, retry_after_seconds)."""
    global blocked_count
    limit = limits()[bucket]
    now = now or time.time()
    with _lock:
        q = _hits[(client, bucket)]
        while q and now - q[0] >= 60:
            q.popleft()
        if len(q) + cost > limit:
            blocked_count += 1
            return False, max(1, int(60 - (now - q[0])) + 1) if q else 60
        q.extend([now] * cost)
        return True, 0


def reset():
    global blocked_count
    with _lock:
        _hits.clear()
        blocked_count = 0
