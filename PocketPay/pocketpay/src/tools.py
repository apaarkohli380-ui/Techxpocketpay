"""tools.py - READ-ONLY mock services the agent can use (stage 4).

Rules for every tool: one job, validate the input, return a SHORT result, never write.
(The only write function is db.update_payment_state.)
"""
import re
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

import config
from src import db

_POOL = ThreadPoolExecutor(max_workers=8)
HANDLE_RE = re.compile(r"^@[a-z0-9_]{2,30}$")


def with_timeout(fn, *args, seconds=None):
    """Run a tool with a time limit. On timeout return {"status": "timeout"} instead of crashing."""
    seconds = seconds or config.TOOL_TIMEOUT_SECONDS
    fut = _POOL.submit(fn, *args)
    try:
        return fut.result(timeout=seconds)
    except FutureTimeout:
        return {"status": "timeout", "error": f"tool did not answer within {seconds}s"}
    except Exception as err:  # a tool bug must not crash the agent
        return {"status": "error", "error": str(err)[:200]}


def get_transaction_context(txn_id):
    """Look up one transaction and the sender's history with this recipient."""
    if not isinstance(txn_id, str) or not re.match(r"^[A-Za-z0-9_-]{1,40}$", txn_id):
        return {"status": "error", "error": "invalid txn_id"}
    conn = db.connect()
    try:
        t = db.row(conn, "SELECT * FROM transactions WHERE txn_id=?", txn_id)
        if not t:
            return {"status": "not_found"}
        h = db.row(conn, "SELECT times_paid FROM payment_history WHERE sender=? AND recipient=?",
                   t["sender"], t["recipient"]) if t["recipient"] else None
        bal = db.row(conn, "SELECT balance_aed FROM students WHERE handle=?", t["sender"])
        return {"status": "ok", "txn_id": txn_id, "sender": t["sender"], "recipient": t["recipient"],
                "amount_aed": t["amount_aed"], "created_at": t["created_at"],
                "paid_recipient_before": h["times_paid"] if h else 0,
                "wallet_balance_aed": bal["balance_aed"] if bal else None}
    finally:
        conn.close()


def verify_campus_recipient(handle):
    """Is the recipient a verified campus vendor or a peer, and how trusted are they?"""
    if handle is None or handle == "":
        return {"status": "missing"}
    handle = str(handle).strip().lower()
    if not HANDLE_RE.match(handle):
        return {"status": "error", "error": "invalid handle format"}
    conn = db.connect()
    try:
        r = db.row(conn, "SELECT * FROM recipients WHERE handle=?", handle)
    finally:
        conn.close()
    if not r:
        return {"status": "not_found", "handle": handle}
    if r["simulate_timeout"]:
        time.sleep(config.TOOL_TIMEOUT_SECONDS + 1.5)   # mock outage: slower than the limit
    return {"status": "ok", "handle": handle, "name": r["display_name"], "kind": r["kind"],
            "verified": bool(r["verified"]), "trust_score": r["trust_score"],
            "account_age_days": r["account_age_days"], "scam_reports": r["scam_reports"]}


# Tiny slang dictionary the AI can look up (a read-only tool).
SLANG = {
    "bro": "friend", "fam": "friend / close group", "no cap": "no lie, honestly", "cap": "a lie",
    "fr": "for real", "fr fr": "for real, very serious", "lowkey": "a little / secretly",
    "highkey": "very / openly", "bussin": "really good", "yeet": "throw away / get rid of fast",
    "yeeted": "thrown away / gone fast", "drip": "stylish clothes", "slide": "send (money or a message)",
    "ong": "on god, I promise", "sus": "suspicious", "w": "a win", "l": "a loss", "b4": "before",
    "tix": "tickets", "pass": "event pass / ticket", "acc": "account", "u": "you", "thx": "thanks",
    "rn": "right now", "ngl": "not gonna lie", "bet": "okay, deal", "goated": "the best",
}


def lookup_slang(term):
    term = str(term or "").strip().lower()[:30]
    if not term:
        return {"status": "error", "error": "empty term"}
    if term in SLANG:
        return {"status": "ok", "term": term, "meaning": SLANG[term]}
    return {"status": "unknown", "term": term, "note": "not in the campus slang dictionary"}
