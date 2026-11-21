"""db.py - SQLite memory + the ONE write gateway, update_payment_state().

Everything that changes a payment goes through update_payment_state(). It checks the
allowed state transitions, re-checks the guard decision, and writes inside a single
SQLite transaction: either every change is saved, or (on any error) none are.
"""
import json
import sqlite3
from datetime import datetime, timezone

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS students (handle TEXT PRIMARY KEY, name TEXT, balance_aed REAL, age INTEGER);  -- age: HS-1.5
CREATE TABLE IF NOT EXISTS recipients (
    handle TEXT PRIMARY KEY, display_name TEXT, kind TEXT,          -- vendor | peer
    verified INTEGER, trust_score INTEGER, account_age_days INTEGER,
    scam_reports INTEGER DEFAULT 0, simulate_timeout INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS payment_history (sender TEXT, recipient TEXT, times_paid INTEGER,
    PRIMARY KEY (sender, recipient));
CREATE TABLE IF NOT EXISTS transactions (
    txn_id TEXT PRIMARY KEY, sender TEXT, recipient TEXT, amount_aed REAL,
    message TEXT, created_at TEXT, ticket_image TEXT);
CREATE TABLE IF NOT EXISTS cases (
    case_id INTEGER PRIMARY KEY AUTOINCREMENT, txn_id TEXT, state TEXT,
    decision TEXT, decision_reason TEXT, ai_provider TEXT, ai_json TEXT,
    student_message TEXT, retriggers INTEGER DEFAULT 0, created_at TEXT, updated_at TEXT,
    active INTEGER DEFAULT 1,                  -- 0 = an old result replaced by a what-if re-run (kept for the audit)
    confirmed_at TEXT,                         -- HS-1.4: when the student confirmed (starts the cancel window)
    approvals_needed TEXT,                     -- HS-1.5: extra approver roles Python decided on, e.g. "guardian"
    metrics_json TEXT);                        -- Round 3: latency, AI calls, tokens and cost for this request
-- only ONE active case per transaction, so a payment can never be processed twice
CREATE UNIQUE INDEX IF NOT EXISTS one_active_case ON cases(txn_id) WHERE active = 1;
CREATE TABLE IF NOT EXISTS decision_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER, step INTEGER,
    kind TEXT, title TEXT, detail TEXT, data TEXT, ts TEXT);    -- kind: AI | CODE | HUMAN
CREATE TABLE IF NOT EXISTS link_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT, final_url TEXT, domain_age_days INTEGER,
    has_payment_form INTEGER, blocklist_hit INTEGER, ai_verdict TEXT, ai_reason TEXT,
    rule_decision TEXT, checked_at TEXT, facts TEXT);
CREATE TABLE IF NOT EXISTS domain_registry (      -- fake WHOIS/DNS for the sandbox
    domain TEXT PRIMARY KEY, age_days INTEGER, redirects_to TEXT, local_page TEXT,
    blocklisted INTEGER DEFAULT 0, simulate_timeout INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS tickets (
    code TEXT PRIMARY KEY, event TEXT, seat TEXT, owner_handle TEXT, status TEXT);  -- valid | used
CREATE TABLE IF NOT EXISTS ticket_uploads (
    id INTEGER PRIMARY KEY AUTOINCREMENT, image_hash TEXT, code TEXT, seller TEXT, ts TEXT);
-- Round 3 family + call features
CREATE TABLE IF NOT EXISTS guardians (            -- guardian personas, each linked to one student
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, relation TEXT, email TEXT, phone TEXT,
    student_handle TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS budgets (              -- weekly spending budget a guardian sets for a younger student
    student_handle TEXT PRIMARY KEY, weekly_aed REAL, set_by TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS past_payments (        -- wallet history from before the demo (synthetic), for reports
    id INTEGER PRIMARY KEY AUTOINCREMENT, student_handle TEXT, recipient TEXT, amount_aed REAL,
    state TEXT, ts TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS guardian_reports (     -- the weekly report each guardian receives
    id INTEGER PRIMARY KEY AUTOINCREMENT, guardian_id INTEGER, student_handle TEXT, period_start TEXT,
    period_end TEXT, created_at TEXT, report_json TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS one_weekly_report ON guardian_reports(guardian_id, student_handle, period_start);
CREATE TABLE IF NOT EXISTS phone_numbers (        -- caller database for the call guard
    number TEXT PRIMARY KEY, label TEXT, kind TEXT, verified INTEGER, scam_reports INTEGER DEFAULT 0, last_report TEXT);
CREATE TABLE IF NOT EXISTS calls (                -- checked calls: summary only, never the full transcript
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, student_handle TEXT, number TEXT, duration_s REAL,
    verdict TEXT, categories TEXT, summary TEXT, evidence TEXT, ai TEXT);
CREATE TABLE IF NOT EXISTS app_messages (         -- in-app messages to one student (or their guardian)
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, to_handle TEXT, kind TEXT, title TEXT, body TEXT);
CREATE TABLE IF NOT EXISTS rule_changes (    -- Round 3: who changed which rule, and when
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, who TEXT, rule TEXT, old_value TEXT, new_value TEXT);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT);  -- e.g. inbox-scan consent
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, text TEXT, url TEXT, recipient TEXT, ts TEXT);
"""

# Which state changes are allowed, and who may make them.
ALLOWED = {
    ("RECEIVED", "CLEARED"): {"agent"},
    ("RECEIVED", "PENDING_CONFIRMATION"): {"agent"},
    ("RECEIVED", "ESCALATED"): {"agent"},
    # HS-1.4: a student's "confirm" starts a cancel window instead of paying at once
    ("PENDING_CONFIRMATION", "CONFIRMED_CANCELLABLE"): {"student"},
    ("PENDING_CONFIRMATION", "CANCELLED"): {"student", "timer"},   # timer: nobody answered in time (safe default)
    ("CONFIRMED_CANCELLABLE", "CANCELLED"): {"student", "timer"},  # student: inside the window; timer: only if release fails
    ("CONFIRMED_CANCELLABLE", "RELEASED"): {"timer"},         # only after the window (checked below)
    # HS-1.5: under-16 peer transfers wait for the guardian, not the student
    ("RECEIVED", "PENDING_GUARDIAN"): {"agent"},
    ("PENDING_GUARDIAN", "CLEARED"): {"guardian"},
    ("PENDING_GUARDIAN", "CANCELLED"): {"guardian", "student", "timer"},
    ("PENDING_GUARDIAN", "ESCALATED"): {"staff"},
    ("PENDING_CONFIRMATION", "ESCALATED"): {"staff"},
    ("ESCALATED", "CLEARED"): {"staff"},
    ("ESCALATED", "CANCELLED"): {"staff"},
}
# "What if" re-run: any result can be REVERSED (refunded if it was paid) so the same payment can be
# checked again with new rules. The old case and its full log are KEPT, just marked inactive.
for _s in ("RECEIVED", "CLEARED", "PENDING_CONFIRMATION", "ESCALATED", "CANCELLED", "REVERSED"):
    ALLOWED[(_s, "REVERSED")] = {"whatif"}
# TechX manual, stage 7a: even automatic actions must stay reversible. Staff can undo a cleared
# payment (money refunded); the case stays visible as REVERSED with its full log.
ALLOWED[("CLEARED", "REVERSED")] = {"whatif", "staff"}
for _s in ("CONFIRMED_CANCELLABLE", "PENDING_GUARDIAN"):
    ALLOWED[(_s, "REVERSED")] = {"whatif"}
ALLOWED[("RELEASED", "REVERSED")] = {"whatif", "staff"}
PAID_STATES = ("CLEARED", "RELEASED")         # the states where money has actually moved
# The agent may only move a case to the state that matches the CODE guard's decision.
DECISION_TO_STATE = {"CLEAR": "CLEARED", "HOLD_FOR_CONFIRMATION": "PENDING_CONFIRMATION",
                     "ESCALATE": "ESCALATED"}


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path=None):
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path or config.DB_PATH), timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_schema(conn):
    conn.executescript(SCHEMA)
    conn.commit()


def schema_outdated():
    """True if the saved database comes from an older PocketPay (before what-if cases were kept)."""
    conn = connect()
    try:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(cases)").fetchall()]
        scols = [r[1] for r in conn.execute("PRAGMA table_info(students)").fetchall()]
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table','index')").fetchall()}
        return bool(cols) and ("active" not in cols or "confirmed_at" not in cols or "age" not in scols
                               or "metrics_json" not in cols or "rule_changes" not in tables or "guardians" not in tables
                               or "one_weekly_report" not in tables)
    finally:
        conn.close()


def row(conn, sql, *args):
    r = conn.execute(sql, args).fetchone()
    return dict(r) if r else None


def rows(conn, sql, *args):
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def log_step(conn, case_id, step, kind, title, detail="", data=None, commit=True):
    """Stage 9: every input, tool call, decision and approver is written here."""
    conn.execute(
        "INSERT INTO decision_log (case_id, step, kind, title, detail, data, ts) VALUES (?,?,?,?,?,?,?)",
        (case_id, step, kind, title, detail, json.dumps(data, default=str) if data is not None else None, now_iso()))
    if commit:
        conn.commit()


class StateChangeRefused(Exception):
    pass


def update_payment_state(conn, case_id, new_state, actor, reason, who=None):
    """THE single write gateway (stage 8). Returns the new state or raises StateChangeRefused.

    1. Load the case and check the transition is allowed for this actor.
    2. Re-check the guard: the agent can only apply the state its CODE decision allows.
    3. In ONE transaction: move money (if CLEARED), update the case, write the log.
       Any error -> rollback, nothing is half-saved.
    """
    case = row(conn, "SELECT * FROM cases WHERE case_id=?", case_id)
    if not case:
        raise StateChangeRefused(f"case {case_id} not found")
    old = case["state"]
    allowed_actors = ALLOWED.get((old, new_state))
    if not allowed_actors or actor not in allowed_actors:
        raise StateChangeRefused(f"{actor} may not move case {case_id} from {old} to {new_state}")
    if actor == "agent":
        allowed_state = DECISION_TO_STATE.get(case["decision"])
        # HS-1.5: if Python decided a guardian must approve, a clear or hold becomes PENDING_GUARDIAN
        if "guardian" in (case.get("approvals_needed") or "") and case["decision"] in ("CLEAR", "HOLD_FOR_CONFIRMATION"):
            allowed_state = "PENDING_GUARDIAN"
        if allowed_state != new_state:
            raise StateChangeRefused(f"guard re-check failed: decision {case['decision']} does not allow {new_state}")
    # Round 3: the timer may only cancel a payment that has waited longer than the approval timeout
    if actor == "timer" and new_state == "CANCELLED" and old in ("PENDING_CONFIRMATION", "PENDING_GUARDIAN"):
        from src.round3 import approval_timeout
        ok, why = approval_timeout.expired(case["updated_at"])
        if not ok:
            raise StateChangeRefused(f"auto-cancel refused: {why}")
    # HS-1.4: the cancel window, checked by the clock in Python
    if old == "CONFIRMED_CANCELLABLE":
        from src.round2 import cancel_window
        if new_state == "CANCELLED" and actor == "timer":       # window over and the money couldn't be sent
            ok, why = cancel_window.can_release(case["confirmed_at"])
        else:
            ok, why = (cancel_window.can_cancel(case["confirmed_at"]) if new_state == "CANCELLED"
                       else cancel_window.can_release(case["confirmed_at"]) if new_state == "RELEASED" else (True, ""))
        if not ok:
            raise StateChangeRefused(f"{new_state.lower()} refused: {why}")

    txn = row(conn, "SELECT * FROM transactions WHERE txn_id=?", case["txn_id"])
    try:
        with conn:  # BEGIN ... COMMIT, or ROLLBACK on exception
            if new_state in PAID_STATES:      # the only places money leaves the wallet
                bal = row(conn, "SELECT balance_aed FROM students WHERE handle=?", txn["sender"])
                if bal is None or bal["balance_aed"] < txn["amount_aed"]:
                    raise StateChangeRefused("insufficient wallet balance - nothing was changed")
                conn.execute("UPDATE students SET balance_aed = balance_aed - ? WHERE handle=?",
                             (txn["amount_aed"], txn["sender"]))
                if txn["recipient"]:
                    conn.execute(
                        "INSERT INTO payment_history (sender, recipient, times_paid) VALUES (?,?,1) "
                        "ON CONFLICT(sender, recipient) DO UPDATE SET times_paid = times_paid + 1",
                        (txn["sender"], txn["recipient"]))
            if new_state == "REVERSED":
                if old in PAID_STATES:          # undo the payment: money back, history back
                    conn.execute("UPDATE students SET balance_aed = balance_aed + ? WHERE handle=?",
                                 (txn["amount_aed"], txn["sender"]))
                    conn.execute("UPDATE payment_history SET times_paid = MAX(0, times_paid - 1) "
                                 "WHERE sender=? AND recipient=?", (txn["sender"], txn["recipient"]))
                if actor == "whatif":           # replaced by a re-run: hide it, but keep it for the audit
                    conn.execute("UPDATE cases SET active=0 WHERE case_id=?", (case_id,))
            if new_state == "CONFIRMED_CANCELLABLE":   # HS-1.4: the cancel window starts now
                conn.execute("UPDATE cases SET confirmed_at=? WHERE case_id=?", (now_iso(), case_id))
            conn.execute("UPDATE cases SET state=?, updated_at=? WHERE case_id=?", (new_state, now_iso(), case_id))
            last = row(conn, "SELECT COALESCE(MAX(step),0) AS s FROM decision_log WHERE case_id=?", case_id)["s"]
            kind = "CODE" if actor in ("agent", "whatif", "timer") else "HUMAN"
            log_step(conn, case_id, last + 1, kind, f"STATE {old} -> {new_state}",
                     f"update_payment_state() by {who or actor}: {reason}", {"actor": actor, "who": who}, commit=False)
    except StateChangeRefused:
        raise
    except Exception as err:  # any DB error: transaction already rolled back
        raise StateChangeRefused(f"write failed and was rolled back: {err}")
    return new_state
