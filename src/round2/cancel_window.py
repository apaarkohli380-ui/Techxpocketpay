"""HS-1.4 - "Wait, cancel it!"

Students sometimes confirm a risky transfer and regret it seconds later.

The rule (plain Python, enforced inside the single write gateway db.update_payment_state):
  * Confirming a held payment moves it to CONFIRMED_CANCELLABLE and saves confirmed_at.
    NO money moves yet.
  * CANCELLED is allowed only while less than CANCEL_WINDOW_SECONDS (default 120) have passed.
  * RELEASED (the money actually moves) is allowed only AFTER the window has ended.
  * Any other change, like cancelling after the window or cancelling a payment that already cleared,
    is rejected and the attempt is written to the decision log.

No timer loop runs in the background. release_due() is called at the start of every web request
(an event), and it releases any payment whose window has ended. The dashboard shows a countdown and
asks once more when it reaches zero.
"""
from datetime import datetime, timezone

import config


def window_seconds():
    return int(config.rule("CANCEL_WINDOW_SECONDS"))


def _age_seconds(confirmed_at, now=None):
    try:
        t = datetime.fromisoformat(confirmed_at)
    except (TypeError, ValueError):
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return ((now or datetime.now(timezone.utc)) - t).total_seconds()


def seconds_left(confirmed_at, now=None):
    age = _age_seconds(confirmed_at, now)
    return 0 if age is None else max(0, window_seconds() - age)


def can_cancel(confirmed_at, now=None):
    """(ok, reason) for CONFIRMED_CANCELLABLE -> CANCELLED."""
    age = _age_seconds(confirmed_at, now)
    if age is None:
        return False, "no confirmation time saved"
    if age > window_seconds():
        return False, f"the {window_seconds()} s cancel window ended {int(age - window_seconds())} s ago"
    return True, f"cancelled {int(age)} s after confirming, inside the {window_seconds()} s window"


def can_release(confirmed_at, now=None):
    """(ok, reason) for CONFIRMED_CANCELLABLE -> RELEASED."""
    age = _age_seconds(confirmed_at, now)
    if age is None:
        return False, "no confirmation time saved"
    if age < window_seconds():
        return False, f"cancel window still open ({int(window_seconds() - age)} s left)"
    return True, f"cancel window ended after {window_seconds()} s, payment released"


def release_due(conn):
    """Release every payment whose cancel window has ended. Called on each request; returns how many."""
    from src import db
    n = 0
    rows = db.rows(conn, "SELECT case_id, confirmed_at FROM cases WHERE state='CONFIRMED_CANCELLABLE' AND active=1")
    for r in rows:
        ok, reason = can_release(r["confirmed_at"])
        if ok:
            try:
                db.update_payment_state(conn, r["case_id"], "RELEASED", "timer", reason)
                n += 1
            except db.StateChangeRefused as err:
                # e.g. the student spent the money during the window: cancel cleanly instead of leaving the
                # payment stuck forever (the student can no longer cancel it themselves)
                try:
                    db.update_payment_state(conn, r["case_id"], "CANCELLED", "timer",
                                            f"cancel window ended but the payment could not be sent ({err}), so it was cancelled")
                except db.StateChangeRefused:
                    pass
    return n
