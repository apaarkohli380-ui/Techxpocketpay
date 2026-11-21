"""Guardian section: personas, links to students, weekly budgets and weekly reports.

How the pieces connect (all decided by code):
  * A guardian persona is linked to ONE student. Signing in as that guardian lets you approve or decline only
    that student's payments (HS-1.5 + Round 3 role checks), set their budget, and read their reports.
  * Staff choose the age limit for budgets (rule BUDGET_MAX_AGE on the Rules page). For a student younger than
    that, the guardian can set a weekly budget. A payment that would take the student over it goes to the guardian
    (PENDING_GUARDIAN), exactly like the under-16 peer-transfer rule. ESCALATE (proven scams) still wins.
  * Spending = payments made in the app (live cases) + the synthetic wallet history from before the demo
    (past_payments), over a rolling 7 days.
  * Weekly reports are generated automatically for the last full week (Monday to Monday, UAE time) the first time
    the app is used after the week ends: no background loop. A guardian can also ask for one now.
"""
import json
import re
import threading
from datetime import datetime, timedelta, timezone

import config
from src import db

UAE = timezone(timedelta(hours=4))
PAID = ("CLEARED", "RELEASED")
HELD = ("PENDING_CONFIRMATION", "PENDING_GUARDIAN", "CONFIRMED_CANCELLABLE")
HANDLE_RE = re.compile(r"^@[a-z0-9_]{2,30}$")
_due_lock = threading.Lock()          # page loads fire several requests at once: only one may write reports


def _now():
    return datetime.now(timezone.utc)


def _iso(t):
    return t.astimezone(timezone.utc).isoformat(timespec="seconds")


def _parse(ts):
    try:
        t = datetime.fromisoformat(ts)
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


# ---------------- personas ----------------
def list_guardians(conn):
    rows = db.rows(conn, "SELECT g.*, s.name AS student_name, s.age AS student_age FROM guardians g "
                         "LEFT JOIN students s ON s.handle = g.student_handle ORDER BY g.id")
    return rows


def get_guardian(conn, gid):
    return db.row(conn, "SELECT * FROM guardians WHERE id=?", gid)


def add_guardian(conn, payload):
    p = payload or {}
    name = re.sub(r"\s+", " ", str(p.get("name") or "")).strip()[:60]
    relation = re.sub(r"\s+", " ", str(p.get("relation") or "Guardian")).strip()[:40]
    email = str(p.get("email") or "").strip()[:80]
    phone = str(p.get("phone") or "").strip()[:30]
    handle = str(p.get("student_handle") or "").strip().lower()
    if len(name) < 2:
        return {"error": "Give the guardian a name."}
    if email and not re.match(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", email, re.I):
        return {"error": "That email doesn't look right."}
    if not db.row(conn, "SELECT handle FROM students WHERE handle=?", handle):
        return {"error": "Link the guardian to a student account."}
    with conn:
        cur = conn.execute("INSERT INTO guardians (name, relation, email, phone, student_handle, created_at) "
                           "VALUES (?,?,?,?,?,?)", (name, relation, email, phone, handle, db.now_iso()))
    return {"guardian": get_guardian(conn, cur.lastrowid)}


def link_guardian(conn, gid, handle):
    handle = str(handle or "").strip().lower()
    if not get_guardian(conn, gid):
        return {"error": "Guardian not found."}
    if not db.row(conn, "SELECT handle FROM students WHERE handle=?", handle):
        return {"error": "Pick a student account."}
    with conn:
        conn.execute("UPDATE guardians SET student_handle=? WHERE id=?", (handle, gid))
    return {"guardian": get_guardian(conn, gid)}


# ---------------- spending ----------------
def payments(conn, handle, start, end):
    """Every payment the student made in [start, end): live app payments + pre-demo history."""
    out = []
    live = db.rows(conn, "SELECT t.recipient, t.amount_aed, t.created_at AS ts, c.state, c.case_id, t.message "
                         "FROM transactions t JOIN cases c ON c.txn_id = t.txn_id AND c.active = 1 WHERE t.sender = ?", handle)
    for r in live:
        t = _parse(r["ts"])
        if t and start <= t < end:
            out.append({"recipient": r["recipient"] or "(none)", "amount": r["amount_aed"], "state": r["state"], "ts": r["ts"],
                        "case_id": r["case_id"], "note": (r["message"] or "")[:60], "source": "app"})
    for r in db.rows(conn, "SELECT * FROM past_payments WHERE student_handle=?", handle):
        t = _parse(r["ts"])
        if t and start <= t < end:
            out.append({"recipient": r["recipient"], "amount": r["amount_aed"], "state": r["state"], "ts": r["ts"],
                        "case_id": None, "note": r["note"] or "", "source": "history"})
    return sorted(out, key=lambda x: x["ts"], reverse=True)


def spent(conn, handle, start, end):
    return round(sum(p["amount"] for p in payments(conn, handle, start, end) if p["state"] in PAID), 2)


# ---------------- budgets ----------------
def budget_applies(student):
    age = (student or {}).get("age")
    return age is not None and age < config.rule("BUDGET_MAX_AGE")


def get_budget(conn, handle):
    return db.row(conn, "SELECT * FROM budgets WHERE student_handle=?", handle)


def set_budget(conn, handle, weekly, who):
    student = db.row(conn, "SELECT handle, age FROM students WHERE handle=?", handle)
    if not student:
        return {"error": "Student not found."}
    if not budget_applies(student):
        return {"error": f"Budgets are for students under {int(config.rule('BUDGET_MAX_AGE'))} (set by staff on the Rules page)."}
    with conn:
        if weekly in (None, "", 0, "0"):
            conn.execute("DELETE FROM budgets WHERE student_handle=?", (handle,))
            return {"budget": None}
        try:
            w = round(float(weekly), 2)
        except (TypeError, ValueError):
            return {"error": "The budget must be a number."}
        if not 1 <= w <= 5000:
            return {"error": "Set a weekly budget between AED 1 and AED 5,000."}
        conn.execute("INSERT INTO budgets VALUES (?,?,?,?) ON CONFLICT(student_handle) DO UPDATE SET "
                     "weekly_aed=excluded.weekly_aed, set_by=excluded.set_by, updated_at=excluded.updated_at",
                     (handle, w, who, db.now_iso()))
    return {"budget": get_budget(conn, handle)}


def budget_status(conn, handle, amount=0.0, now=None):
    """For the agent: would this payment take a younger student over the weekly budget their guardian set?"""
    student = db.row(conn, "SELECT handle, age FROM students WHERE handle=?", handle) or {}
    b = get_budget(conn, handle)
    now = now or _now()
    used = spent(conn, handle, now - timedelta(days=7), now + timedelta(minutes=5))
    applies = bool(b) and budget_applies(student)
    weekly = b["weekly_aed"] if b else None
    after = round(used + (amount or 0), 2)
    return {"applies": applies, "weekly": weekly, "spent": used, "after": after, "set_by": b["set_by"] if b else None,
            "over": bool(applies and after > weekly), "age_limit": int(config.rule("BUDGET_MAX_AGE"))}


# ---------------- reports ----------------
def _tier_of(conn, handle):
    from src.round3 import recipients
    r = db.row(conn, "SELECT * FROM recipients WHERE handle=?", handle)
    return (recipients.tier(r), r["display_name"], r["kind"]) if r else ("unknown", handle, "unknown")


def report(conn, handle, start, end):
    """Detailed report for one student over [start, end)."""
    pays = payments(conn, handle, start, end)
    prev = spent(conn, handle, start - (end - start), start)
    paid = [p for p in pays if p["state"] in PAID]
    total = round(sum(p["amount"] for p in paid), 2)
    by_rec = {}
    for p in paid:
        r = by_rec.setdefault(p["recipient"], {"recipient": p["recipient"], "amount": 0.0, "count": 0})
        r["amount"] = round(r["amount"] + p["amount"], 2)
        r["count"] += 1
    recs = sorted(by_rec.values(), key=lambda r: -r["amount"])
    for r in recs:
        r["tier"], r["name"], r["kind"] = _tier_of(conn, r["recipient"])
    days = []
    d0 = start.astimezone(UAE).replace(hour=0, minute=0, second=0, microsecond=0)
    while d0 < end:
        d1 = d0 + timedelta(days=1)
        days.append({"day": d0.strftime("%a %d"), "amount": round(sum(p["amount"] for p in paid
                                                                        if d0 <= _parse(p["ts"]) < d1), 2)})
        d0 = d1
    shops = round(sum(r["amount"] for r in recs if r["kind"] == "vendor"), 2)
    risky = [r for r in recs if r["tier"] in ("medium", "risky", "unknown")]
    blocked = [p for p in pays if p["state"] == "ESCALATED"]
    held = [p for p in pays if p["state"] in HELD]
    cancelled = [p for p in pays if p["state"] in ("CANCELLED", "REVERSED")]
    calls = db.rows(conn, "SELECT ts, number, verdict, categories, summary FROM calls WHERE student_handle=? ORDER BY id DESC", handle)
    calls = [c for c in calls if (t := _parse(c["ts"])) and start <= t < end and c["verdict"] != "SAFE"]
    student = db.row(conn, "SELECT handle, name, age, balance_aed FROM students WHERE handle=?", handle) or {}
    b = get_budget(conn, handle)
    budget = None
    if b and budget_applies(student):
        budget = {"weekly": b["weekly_aed"], "spent_last_7_days": spent(conn, handle, end - timedelta(days=7), end),
                  "set_by": b["set_by"]}
    pending = db.rows(conn, "SELECT c.case_id, t.recipient, t.amount_aed, c.decision_reason FROM cases c "
                            "JOIN transactions t ON t.txn_id=c.txn_id WHERE c.state='PENDING_GUARDIAN' AND c.active=1 "
                            "AND t.sender=?", handle)
    # plain-language highlights, worked out by code
    notes = []
    if budget:
        pct = round(100 * budget["spent_last_7_days"] / budget["weekly"]) if budget["weekly"] else 0
        notes.append(f"Used {pct}% of the AED {budget['weekly']:,.0f} weekly budget.")
    if prev:
        change = round(100 * (total - prev) / prev)
        notes.append(f"Spending is {'up' if change >= 0 else 'down'} {abs(change)}% on the week before (AED {prev:,.2f}).")
    if recs:
        notes.append(f"Most money went to {recs[0]['name']} ({recs[0]['recipient']}): AED {recs[0]['amount']:,.2f} "
                     f"in {recs[0]['count']} payment{'s' if recs[0]['count'] > 1 else ''}.")
    if risky:
        notes.append(f"AED {sum(r['amount'] for r in risky):,.2f} went to accounts that are not fully trusted: "
                     + ", ".join(r["recipient"] for r in risky[:3]) + ".")
    if blocked:
        notes.append(f"{len(blocked)} scam payment{'s were' if len(blocked) > 1 else ' was'} stopped before any money left.")
    if calls:
        notes.append(f"{len(calls)} suspicious call{'s were' if len(calls) > 1 else ' was'} flagged by the call guard.")
    if pending:
        notes.append(f"{len(pending)} payment{'s are' if len(pending) > 1 else ' is'} waiting for your approval.")
    if not pays:
        notes.append("No payments this week.")
    return {"student": student, "period_start": _iso(start), "period_end": _iso(end),
            "total_spent": total, "payments": len(paid), "average": round(total / len(paid), 2) if paid else 0,
            "biggest": max((p["amount"] for p in paid), default=0), "previous_week": prev,
            "shops": shops, "people": round(total - shops, 2), "recipients": recs, "by_day": days,
            "blocked": blocked, "held": held, "cancelled": cancelled, "calls": calls, "budget": budget,
            "pending_approvals": pending, "notes": notes, "transactions": pays[:40]}


def last_full_week(now=None):
    now = (now or _now()).astimezone(UAE)
    monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return monday - timedelta(days=7), monday


def generate_due(conn, now=None):
    """The weekly report: made once for the last full week, the first time the app is used after it ends."""
    start, end = last_full_week(now)
    made = 0
    if not _due_lock.acquire(blocking=False):
        return 0                      # another request is already making them
    try:
        made = _generate(conn, start, end)
    finally:
        _due_lock.release()
    return made


def _generate(conn, start, end):
    made = 0
    for g in db.rows(conn, "SELECT id, student_handle FROM guardians"):
        if db.row(conn, "SELECT id FROM guardian_reports WHERE guardian_id=? AND student_handle=? AND period_start=?",
                  g["id"], g["student_handle"], _iso(start)):
            continue
        rep = report(conn, g["student_handle"], start, end)
        with conn:
            cur = conn.execute("INSERT OR IGNORE INTO guardian_reports (guardian_id, student_handle, period_start, period_end, "
                               "created_at, report_json) VALUES (?,?,?,?,?,?)", (g["id"], g["student_handle"], _iso(start),
                                                                                  _iso(end), db.now_iso(), json.dumps(rep)))
        made += cur.rowcount
    return made


def make_now(conn, gid):
    """'Send me a report now': the last 7 days, saved to the guardian's report list."""
    g = get_guardian(conn, gid)
    end = _now()
    start = end - timedelta(days=7)
    rep = report(conn, g["student_handle"], start, end)
    with conn:
        conn.execute("INSERT INTO guardian_reports (guardian_id, student_handle, period_start, period_end, created_at, "
                     "report_json) VALUES (?,?,?,?,?,?)", (gid, g["student_handle"], _iso(start), _iso(end), db.now_iso(),
                                                           json.dumps(rep)))
    return rep


def reports_for(conn, gid):
    rows = db.rows(conn, "SELECT id, student_handle, period_start, period_end, created_at, report_json FROM guardian_reports "
                         "WHERE guardian_id=? ORDER BY id DESC LIMIT 12", gid)
    for r in rows:
        r["report"] = json.loads(r.pop("report_json"))
    return rows
