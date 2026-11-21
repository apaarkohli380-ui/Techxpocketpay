"""Preset recipients for the "To" picker, grouped Safe / Medium risk / Risky, and adding your own.

The tier is only a LABEL to help pick test cases. It is computed by code from the recipient's record and
never decides anything: guards.decide() still applies every rule to every payment.
  risky  = 1+ scam reports, or trust score under 25
  safe   = verified, or trust 70+ with an account older than NEW_ACCOUNT_DAYS and no reports
  medium = everything else
Recipients with simulate_timeout=1 are test fixtures (their lookup is made to time out) and are listed
separately.
"""
import re

import config
from src import db

HANDLE_RE = re.compile(r"^@[a-z0-9_]{2,30}$")
TIER_ORDER = {"safe": 0, "medium": 1, "risky": 2, "test": 3}


def tier(r):
    if r.get("simulate_timeout"):
        return "test"
    if (r.get("scam_reports") or 0) >= 1 or (r.get("trust_score") or 0) < 25:
        return "risky"
    if r.get("verified") or ((r.get("trust_score") or 0) >= 70
                             and (r.get("account_age_days") or 0) >= config.rule("NEW_ACCOUNT_DAYS")):
        return "safe"
    return "medium"


def list_recipients(conn):
    rows = db.rows(conn, "SELECT handle, display_name, kind, verified, trust_score, account_age_days, scam_reports, "
                         "simulate_timeout FROM recipients")
    for r in rows:
        r["tier"] = tier(r)
    return sorted(rows, key=lambda r: (TIER_ORDER[r["tier"]], r["kind"] != "vendor", r["handle"]))


def _int(v, lo, hi, name):
    try:
        n = int(float(str(v).strip()))
    except ValueError:
        raise ValueError(f"{name} must be a number")
    if not lo <= n <= hi:
        raise ValueError(f"{name} must be between {lo} and {hi}")
    return n


def add_recipient(payload, conn=None):
    """Returns {"recipient": {...}, "warning": "..."?} or {"error": "..."}. Every field is checked here."""
    p = payload or {}
    handle = str(p.get("handle") or "").strip().lower()
    if handle and not handle.startswith("@"):
        handle = "@" + handle
    if not HANDLE_RE.match(handle):
        return {"error": "Handle must be @ followed by 2-30 lowercase letters, numbers or _ (e.g. @canteen_xyz)"}
    kind = "vendor" if str(p.get("kind", "peer")).lower() in ("vendor", "shop") else "peer"
    name = re.sub(r"\s+", " ", str(p.get("display_name") or "").strip())[:40] or handle
    try:
        trust = _int(p.get("trust_score", 50), 0, 100, "Trust score")
        age = _int(p.get("account_age_days", 30), 0, 5000, "Account age")
        reports = _int(p.get("scam_reports", 0), 0, 50, "Scam reports")
    except ValueError as err:
        return {"error": str(err)}
    verified = 1 if str(p.get("verified", "")).lower() in ("1", "true", "yes", "on") else 0
    own = conn is None
    conn = conn or db.connect()
    try:
        if db.row(conn, "SELECT handle FROM recipients WHERE handle=? UNION SELECT handle FROM students WHERE handle=?",
                  handle, handle):
            return {"error": f"{handle} already exists. Pick another handle."}
        from src.round2 import lookalike_names
        look = lookalike_names.check(conn, handle)
        with conn:
            conn.execute("INSERT INTO recipients (handle, display_name, kind, verified, trust_score, account_age_days, "
                         "scam_reports, simulate_timeout) VALUES (?,?,?,?,?,?,?,0)",
                         (handle, name, kind, verified, trust, age, reports))
        rec = {"handle": handle, "display_name": name, "kind": kind, "verified": verified, "trust_score": trust,
               "account_age_days": age, "scam_reports": reports, "simulate_timeout": 0}
        rec["tier"] = tier(rec)
        out = {"recipient": rec}
        if look:
            out["warning"] = (f"{handle} looks like the verified vendor {look['lookalike_of']}: payments to it will be "
                              "escalated as a fake vendor (HS-1.2).")
        return out
    finally:
        if own:
            conn.close()
