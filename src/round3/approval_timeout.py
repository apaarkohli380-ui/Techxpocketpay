"""Round 3 safety case 2: "a risky request waits for a person; if nobody approves, the safe default applies".

A payment waiting for the student (PENDING_CONFIRMATION) or a guardian (PENDING_GUARDIAN) is cancelled
automatically once APPROVAL_TIMEOUT_MINUTES (default 30) pass with no answer. Nothing is paid.
Escalated payments are not touched: they are already with staff, which is the safe place for them.

Like the cancel window, there is no background loop: expire_due() runs at the start of each web request,
and the gateway itself re-checks the time before it lets the "timer" cancel anything.
"""
from datetime import datetime, timezone

import config


def timeout_minutes():
    return int(config.rule("APPROVAL_TIMEOUT_MINUTES"))


def _age_seconds(since, now=None):
    try:
        t = datetime.fromisoformat(since)
    except (TypeError, ValueError):
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return ((now or datetime.now(timezone.utc)) - t).total_seconds()


def seconds_left(since, now=None):
    age = _age_seconds(since, now)
    return 0 if age is None else max(0, timeout_minutes() * 60 - age)


def expired(since, now=None):
    """(ok, reason) for an automatic cancel by the timer."""
    age = _age_seconds(since, now)
    if age is None:
        return False, "no waiting time saved"
    if age < timeout_minutes() * 60:
        return False, f"still inside the {timeout_minutes()} min approval time ({int(timeout_minutes() * 60 - age)} s left)"
    return True, f"nobody answered within {timeout_minutes()} min, so the safe default applied: cancelled, nothing paid"


def expire_due(conn):
    """Cancel every payment whose approval time has run out. Returns how many."""
    from src import db
    n = 0
    for r in db.rows(conn, "SELECT case_id, updated_at FROM cases WHERE active=1 "
                           "AND state IN ('PENDING_CONFIRMATION','PENDING_GUARDIAN')"):
        ok, reason = expired(r["updated_at"])
        if ok:
            try:
                db.update_payment_state(conn, r["case_id"], "CANCELLED", "timer", reason)
                n += 1
            except db.StateChangeRefused:
                pass
    return n
